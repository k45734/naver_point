import asyncio
import base64
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import pytz
import requests
from bs4 import BeautifulSoup
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from dotenv import load_dotenv
from playwright.async_api import async_playwright
from telegram import Bot

import fetch_url
from database import Database
from models import CampaignUrl, UrlVisit, User

load_dotenv()
seoul_tz = pytz.timezone("Asia/Seoul")
db = Database()

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = (
    os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    or os.environ.get("SUPABASE_KEY")
    or os.environ.get("SUPABASE_ANON_KEY")
    or ""
).strip()
SUPABASE_SESSION_TABLE = (
    os.environ.get("SUPABASE_SESSION_TABLE", "session_states").strip()
    or "session_states"
)
STORAGE_STATE_KEY = os.environ.get("STORAGE_STATE_KEY", "").strip()


def derive_aes_key(key_str: str) -> bytes:
    try:
        raw = base64.b64decode(key_str, validate=True)
        if len(raw) == 32:
            return raw
    except Exception:
        pass
    return hashlib.sha256(key_str.encode("utf-8")).digest()


def encrypt_state_payload_b64(state_obj: dict | str, key_str: str) -> str:
    raw_bytes = (
        state_obj.encode("utf-8")
        if isinstance(state_obj, str)
        else json.dumps(state_obj, ensure_ascii=False).encode("utf-8")
    )
    key = derive_aes_key(key_str)
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, raw_bytes, None)
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def decrypt_state_payload_b64(payload_b64: str, key_str: str) -> dict:
    blob = base64.b64decode(payload_b64.strip(), validate=True)
    if len(blob) < 13:
        raise ValueError("암호화된 세션 데이터가 손상되었습니다.")
    nonce, ciphertext = blob[:12], blob[12:]
    key = derive_aes_key(key_str)
    plaintext = AESGCM(key).decrypt(nonce, ciphertext, None)
    parsed = json.loads(plaintext.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("복호화된 storage_state 형식이 올바르지 않습니다.")
    return parsed


def resolve_naver_session_api_key(nid: str) -> str:
    clean_nid = (nid or "").strip()
    key_map = os.environ.get("SESSION_KEY_MAP", "")
    for pair in key_map.split(","):
        if "=" in pair:
            src, dst = pair.split("=", 1)
            if src.strip() == clean_nid and dst.strip():
                return dst.strip()
    prefix = os.environ.get("NAVER_SESSION_PREFIX", "naver_").strip()
    return f"{prefix}{clean_nid}" if prefix else clean_nid


def _supabase_headers(prefer: str | None = None) -> dict[str, str]:
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    return headers


def _supabase_table_url() -> str:
    table = quote(SUPABASE_SESSION_TABLE, safe="")
    return f"{SUPABASE_URL}/rest/v1/{table}"


def _fetch_remote_session_sync(nid: str) -> dict | None:
    if not (SUPABASE_URL and SUPABASE_KEY and STORAGE_STATE_KEY):
        return None

    api_key = resolve_naver_session_api_key(nid)
    try:
        res = requests.get(
            _supabase_table_url(),
            params={
                "api_key": f"eq.{api_key}",
                "select": "payload_b64,updated_at",
                "limit": "1",
            },
            headers=_supabase_headers(),
            timeout=(5, 20),
        )
        if res.status_code != 200:
            print(
                f"[세션저장소] 조회 실패 (nid={nid}, api_key={api_key}): "
                f"HTTP {res.status_code} {res.text[:200]}"
            )
            return None

        rows = res.json()
        if not isinstance(rows, list) or not rows:
            print(f"[세션저장소] 저장된 세션 없음 (nid={nid}, api_key={api_key})")
            return None

        payload_b64 = rows[0].get("payload_b64")
        if not payload_b64:
            return None

        state_dict = decrypt_state_payload_b64(payload_b64, STORAGE_STATE_KEY)
        print(
            f"[세션저장소] 세션 복원 완료 (nid={nid}, api_key={api_key}, "
            f"updated_at={rows[0].get('updated_at')})"
        )
        return state_dict
    except Exception as e:
        print(f"[세션저장소] 세션 조회/복원 실패 (nid={nid}, api_key={api_key}): {e}")
        return None


def _upload_remote_session_sync(nid: str, storage_state: dict | str) -> bool:
    if not (SUPABASE_URL and SUPABASE_KEY and STORAGE_STATE_KEY):
        return False

    api_key = resolve_naver_session_api_key(nid)
    try:
        payload_b64 = encrypt_state_payload_b64(storage_state, STORAGE_STATE_KEY)
        body = {
            "api_key": api_key,
            "payload_b64": payload_b64,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        res = requests.post(
            _supabase_table_url(),
            params={"on_conflict": "api_key"},
            headers=_supabase_headers("resolution=merge-duplicates,return=minimal"),
            json=body,
            timeout=(5, 20),
        )
        if res.status_code not in (200, 201, 204):
            print(
                f"[세션저장소] 업로드 실패 (nid={nid}, api_key={api_key}): "
                f"HTTP {res.status_code} {res.text[:200]}"
            )
            return False

        print(f"[세션저장소] 세션 업로드 완료 (nid={nid}, api_key={api_key})")
        return True
    except Exception as e:
        print(f"[세션저장소] 세션 업로드 실패 (nid={nid}, api_key={api_key}): {e}")
        return False


async def fetch_remote_session_state_async(nid: str) -> dict | None:
    return await asyncio.to_thread(_fetch_remote_session_sync, nid)


async def upload_remote_session_state_async(nid: str, storage_state: dict | str) -> bool:
    return await asyncio.to_thread(_upload_remote_session_sync, nid, storage_state)


def cleanup_local_state_file(state_path: str) -> None:
    if os.environ.get("GITHUB_ACTIONS", "").lower() != "true":
        return
    if state_path and os.path.exists(state_path):
        try:
            os.remove(state_path)
            print(f"[세션저장소] 임시 세션 파일 삭제 완료: {state_path}")
        except OSError as e:
            print(f"[세션저장소] 임시 세션 파일 삭제 실패: {e}")


def get_ua():
    return (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_3 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.3 Mobile/15E148 Safari/604.1"
    )


async def naver_login(page, nid, npw, tt, tci):
    await page.goto("https://new-m.pay.naver.com/pcpay")

    if "nid.naver.com" not in page.url:
        print(f"{nid} - 기존 세션으로 자동 로그인 성공")
        return True

    try:
        await page.wait_for_selector("#id", timeout=5000)
        await page.fill("#id", nid)
        await page.fill("#pw", npw)
        await page.click("#log\\.login")

        await page.wait_for_selector('a:has-text("로그아웃")', timeout=15000)
        return True
    except Exception:
        await page.screenshot(path="login_failed.png", full_page=True)
        print(f"{nid} - 로그인 실패. 스크린샷을 저장했습니다.")
        return False


async def send_telegram_message(token, chat_id, message):
    bot = Bot(token=token)
    await bot.sendMessage(chat_id=chat_id, text=message, disable_notification=True)


async def process_campaign2_link(page, link, session_db):
    await page.goto(link, wait_until="networkidle")
    html_content = await page.content()
    soup = BeautifulSoup(html_content, "html.parser")

    block_divs = soup.find_all(
        "div",
        style=re.compile(r"display\s*:\s*block", re.IGNORECASE),
        class_=lambda x: x != "dimmed",
    )
    block_div = block_divs[0] if block_divs else None
    match = None
    point = 0
    if block_div and "적립돼요" in block_div.text:
        match = re.search(r"네이버페이 포인트(\d+)원이", block_div.text or "")
        if match:
            point = int(match.group(1))
            await page.locator("a.popup_link >> text=포인트 받기").click()
            await asyncio.sleep(3)
            print(
                f"캠페인 URL: {link} - {point} 포인트 획득! - "
                f"{datetime.now(seoul_tz).strftime('%Y-%m-%d %H:%M:%S')}"
            )
    elif block_div:
        block_div_text = " ".join(block_div.text.split())
        print(
            f"캠페인 URL: {link} - {block_div_text} - "
            f"{datetime.now(seoul_tz).strftime('%Y-%m-%d %H:%M:%S')}"
        )
        if "적립 기간이 아닙니다" in block_div.text:
            campaign_url = session_db.query(CampaignUrl).filter_by(url=link).first()
            if campaign_url:
                campaign_url.is_available = False
    await asyncio.sleep(3)
    return point


async def process_campaign_links(page, campaign_links, session_db, nid):
    points = 0

    for link in campaign_links:
        try:
            if link.startswith("https://campaign2"):
                points += await process_campaign2_link(page, link, session_db)
            elif link.startswith("https://s.ppomppu.co.kr"):
                await page.goto(link)
                await page.wait_for_load_state("networkidle")
                redirected_url = page.url
                if redirected_url.startswith("https://campaign2"):
                    points += await process_campaign2_link(page, redirected_url, session_db)
            else:
                await page.goto(link, wait_until="networkidle")
                await asyncio.sleep(5)
                print(
                    f"캠페인 URL: {link} - 방문 완료 - "
                    f"{datetime.now(seoul_tz).strftime('%Y-%m-%d %H:%M:%S')}"
                )
        except Exception as e:
            print(f"캠페인 URL 처리 오류: {link} - {e}")

        existing_visit = (
            session_db.query(UrlVisit).filter_by(url=link, user_id=nid).first()
        )
        if not existing_visit:
            session_db.add(UrlVisit(url=link, user_id=nid, visited_at=datetime.now()))

    return points


async def send_telegram_message_if_needed(tt, tci, nid, campaign_links, points):
    no_paper_alarm = os.environ.get("NO_PAPER_ALARM")
    if tt and tci:
        if (not campaign_links or points == 0) and no_paper_alarm == "True":
            await send_telegram_message(
                tt, tci, f"{nid} - 더 이상 주울 네이버 폐지가 없습니다."
            )
        elif campaign_links and points > 0:
            await send_telegram_message(
                tt,
                tci,
                f"{nid} - {points}원(추정) 폐지 줍기 완료. 적립 내역 확인 - "
                "https://new-m.pay.naver.com/pointshistory/list?depth2Slug=event",
            )


async def process_account(nid, npw, session_db, tt=None, tci=None):
    nid = nid.strip()
    npw = npw.strip()
    print(
        f"{nid} - 네이버 폐지 줍기 시작 - "
        f"{datetime.now(seoul_tz).strftime('%Y-%m-%d %H:%M:%S')}"
    )

    campaign_links = await fetch_url.fetch_naver_campaign_urls(session_db, nid)
    points = 0

    if campaign_links:
        file_path = f"{nid}.json"
        remote_state = await fetch_remote_session_state_async(nid)

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                headless=False,
                args=["--disable-blink-features=AutomationControlled"],
            )

            if remote_state is not None:
                context = await browser.new_context(
                    storage_state=remote_state, user_agent=get_ua()
                )
            elif os.path.exists(file_path):
                context = await browser.new_context(
                    storage_state=file_path, user_agent=get_ua()
                )
            else:
                user = session_db.query(User).filter_by(user_id=nid).first()
                storage_state = user.storage_state if user else None
                context = await browser.new_context(
                    storage_state=storage_state, user_agent=get_ua()
                )

            page = await context.new_page()
            login = await naver_login(page, nid, npw, tt, tci)

            if not login:
                error_msg = (
                    f"❌ {nid} - 로그인 실패! (캡차 발생 또는 비번 불일치)\n"
                    "프로세스를 중단합니다."
                )
                print(error_msg)
                if tt and tci:
                    await send_telegram_message(tt, tci, error_msg)

                await context.close()
                await browser.close()
                cleanup_local_state_file(file_path)
                return

            points = await process_campaign_links(page, campaign_links, session_db, nid)

            storage_state = await context.storage_state()
            session_db.merge(
                User(user_id=nid, storage_state=storage_state, updated_at=datetime.now())
            )
            await context.storage_state(path=file_path)
            await upload_remote_session_state_async(nid, storage_state)
            print(f"{nid} - 세션 갱신 및 저장 완료.")

            await context.close()
            await browser.close()
            cleanup_local_state_file(file_path)
    else:
        print(f"{nid} - 새로 처리할 캠페인 링크가 없습니다.")

    await send_telegram_message_if_needed(tt, tci, nid, campaign_links, points)
    print(
        f"{nid} - 네이버 폐지 줍기 완료 - "
        f"{datetime.now(seoul_tz).strftime('%Y-%m-%d %H:%M:%S')}"
    )


async def process_with_telegram(
    naver_ids, naver_pws, telegram_tokens, telegram_chat_ids, session_db
):
    for nid, npw, tt, tci in zip(
        naver_ids, naver_pws, telegram_tokens, telegram_chat_ids
    ):
        tt = tt.strip()
        tci = tci.strip()
        await process_account(nid, npw, session_db, tt, tci)


async def process_without_telegram(naver_ids, naver_pws, session_db):
    for nid, npw in zip(naver_ids, naver_pws):
        await process_account(nid, npw, session_db)


def delete_old_stuff(session_db):
    current_date = datetime.now()
    sixty_days_ago = current_date - timedelta(days=60)
    try:
        old_urls = session_db.query(CampaignUrl).filter(
            CampaignUrl.date_added < sixty_days_ago
        )
        for old_url in old_urls:
            old_visits = session_db.query(UrlVisit).filter_by(url=old_url.url)
            old_visits.delete()
        old_urls.delete()
        seven_days_ago = current_date - timedelta(days=7)
        session_db.query(User).filter(User.updated_at < seven_days_ago).delete()
    except Exception as e:
        print(f"오래된 데이터 삭제 중 오류 발생 - {e}")


async def main():
    naver_ids = os.environ.get("NAVER_ID", "").split("|")
    naver_pws = os.environ.get("NAVER_PW", "").split("|")
    telegram_token_txt = os.environ.get("TELEGRAM_TOKEN")
    telegram_chat_id_txt = os.environ.get("TELEGRAM_CHAT_ID")
    with db.get_session() as session_db:
        print(
            "캠페인 URL 수집 시작 - "
            + datetime.now(seoul_tz).strftime("%Y-%m-%d %H:%M:%S")
        )
        await fetch_url.save_naver_campaign_urls(session_db)
        print(
            "캠페인 URL 수집 종료 - "
            + datetime.now(seoul_tz).strftime("%Y-%m-%d %H:%M:%S")
        )
        if telegram_token_txt and telegram_chat_id_txt:
            telegram_tokens = telegram_token_txt.split("|")
            telegram_chat_ids = telegram_chat_id_txt.split("|")
            await process_with_telegram(
                naver_ids, naver_pws, telegram_tokens, telegram_chat_ids, session_db
            )
        else:
            await process_without_telegram(naver_ids, naver_pws, session_db)
        delete_old_stuff(session_db)
        session_db.commit()


if __name__ == "__main__":
    asyncio.run(main())
