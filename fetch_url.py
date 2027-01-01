import asyncio
import re
import time
from datetime import datetime
from urllib.parse import urljoin, urlparse

import cloudscraper
import pytz
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

from models import CampaignUrl, UrlVisit

campaign_urls = set()
seoul_tz = pytz.timezone("Asia/Seoul")

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_3 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.3 "
    "Mobile/15E148 Safari/604.1"
)

_scraper = cloudscraper.create_scraper(
    browser={"browser": "chrome", "platform": "windows", "mobile": False}
)


def get_ua():
    return MOBILE_UA


def _build_headers(url: str) -> dict:
    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}/" if parsed.netloc else ""
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
        "User-Agent": (
            MOBILE_UA
            if "m.ppomppu.co.kr" in url
            else (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        ),
    }
    if origin:
        headers["Referer"] = origin
    return headers


def _fetch_sync(url: str, timeout: int = 12) -> tuple[int, str | None]:
    headers = _build_headers(url)
    last_status = None
    for attempt in range(2):
        try:
            response = _scraper.get(url, headers=headers, timeout=timeout)
            last_status = response.status_code
            if response.status_code == 200 and response.text:
                return 200, response.text
            if response.status_code not in (401, 403, 429, 500, 502, 503, 504):
                return response.status_code, None
        except Exception as e:
            if attempt == 1:
                print(f"접속 에러 ({url}): {e}")
        if attempt == 0:
            time.sleep(1.5)
    return last_status or 0, None


async def _fetch_playwright_fallback(url: str) -> str | None:
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=["--disable-blink-features=AutomationControlled"],
            )
            context = await browser.new_context(
                user_agent=MOBILE_UA,
                locale="ko-KR",
                ignore_https_errors=True,
            )
            page = await context.new_page()
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                await page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                await page.wait_for_timeout(3000)
            html = await page.content()
            status = resp.status if resp else None
            title = (await page.title() or "").strip()
            await context.close()
            await browser.close()

            blocked_markers = (
                "just a moment",
                "attention required",
                "access denied",
                "checking your browser",
                "cloudflare",
            )
            lower_title = title.lower()
            if status in (401, 403) or any(m in lower_title for m in blocked_markers):
                print(
                    f"[다모앙] Playwright 차단/챌린지 감지 "
                    f"(status={status}, title={title!r}, len={len(html)})"
                )
                return None
            return html
    except Exception as e:
        print(f"Playwright 폴백 실패 ({url}): {e}")
    return None


async def fetch(url, session=None, allow_playwright: bool = True):
    status, html = await asyncio.to_thread(_fetch_sync, url)
    if status == 200 and html:
        return html

    if allow_playwright and status in (401, 403, 429, 503):
        print(f"접속 실패 (상태코드: {status}) -> Playwright 폴백 시도: {url}")
        fallback_html = await _fetch_playwright_fallback(url)
        if fallback_html:
            return fallback_html

    if status:
        print(f"접속 실패 (상태코드: {status}): {url}")
    return None


async def process_url(url, session, process_func):
    parser = "xml" if "rss" in url.lower() or "feeds" in url.lower() else "html.parser"
    html = await fetch(url, session)
    if html:
        soup = BeautifulSoup(html, parser)
        await process_func(url, soup, session, raw_html=html)


async def process_blogspot_rss(url, soup, session, raw_html=None):
    print(f"\n블로그 RSS 수집 시작 - {datetime.now(seoul_tz).strftime('%Y-%m-%d %H:%M:%S')}")
    initial_count = len(campaign_urls)
    exclude_list = ["new-m.pay.naver.com/pcpay/eventbenefit", "pay.naver.com/about"]

    items = soup.find_all(["item", "entry"])
    if not items:
        items = soup.find_all(lambda tag: tag.name.split(":")[-1] in ["item", "entry"])

    print(f"피드에서 찾은 게시글 후보: {len(items)}개")

    for item in items:
        content_tag = item.find(["description", "content", "summary"])
        if content_tag:
            content_html = content_tag.text
            raw_links = re.findall(r'https?://[^\s<>"]+naver\.com[^\s<>"]*', content_html)
            for href in raw_links:
                if not any(ex in href for ex in exclude_list):
                    campaign_urls.add(href)

    added = len(campaign_urls) - initial_count
    print(f"블로그에서 수집된 URL 수: {added}개")


async def process_ppomppu_url(url, soup, session, raw_html=None):
    print("뽐뿌 URL 수집 시작 - " + datetime.now(seoul_tz).strftime("%Y-%m-%d %H:%M:%S"))
    initial_count = len(campaign_urls)
    base_url = "https://m.ppomppu.co.kr"
    naver_links = [
        a_tag["href"]
        for a_tag in soup.find_all("a", href=True)
        if "네이버페이" in a_tag.text
    ]

    for link in naver_links:
        full_link = urljoin(base_url, link)
        res = await fetch(full_link, session, allow_playwright=False)
        if not res:
            continue
        inner_soup = BeautifulSoup(res, "html.parser")
        for a_tag in inner_soup.find_all("a", class_="noeffect", href=True):
            href = a_tag["href"]
            if href.startswith("https://s.ppomppu.co.kr?idno=coupon") and len(href) > 40:
                campaign_urls.add(href)

    added_count = len(campaign_urls) - initial_count
    print(f"뽐뿌에서 수집된 URL 수: {added_count}")
    print("뽐뿌 URL 수집 종료 - " + datetime.now(seoul_tz).strftime("%Y-%m-%d %H:%M:%S"))


async def process_clien_url(url, soup, session, raw_html=None):
    print(f"클리앙 분석 시작: {url}")
    initial_count = len(campaign_urls)
    base_url = "https://www.clien.net"

    items = soup.find_all("a", {"data-role": "list-title-text"})
    for a_tag in items:
        title = (
            a_tag.get_text()
            .replace("\n", "")
            .replace("\t", "")
            .replace("\r", "")
            .strip()
        )
        if any(kw in title for kw in ["네이버", "N페이", "네페", "NPAY", "포인트"]):
            full_link = urljoin(base_url, a_tag["href"])
            res = await fetch(full_link, session, allow_playwright=False)
            if res:
                inner_soup = BeautifulSoup(res, "html.parser")
                content = inner_soup.select_one(".post_article") or inner_soup.select_one(
                    ".post_content"
                )
                if content:
                    for link in content.find_all("a", href=True):
                        raw_href = link["href"]
                        if "naver.com" in raw_href:
                            campaign_urls.add(raw_href)

    added = len(campaign_urls) - initial_count
    print(f"클리앙 수집 완료: +{added}개")


async def process_damoang_url(url, soup, session, session_db=None, raw_html=None):
    print(f"\n--- 다모앙 실전 분석 시작 ({url}) ---")
    initial_count = len(campaign_urls)
    target_keywords = ["네이버", "N페이", "네페", "NPAY", "포인트", "돈봉투"]

    html_text = raw_html or (soup.decode() if soup else "")
    if not html_text:
        print("[다모앙] HTML이 비어 있어 건너뜁니다.")
        return

    list_match = re.search(r"posts:\s*(\[.*?\])\s*\}\s*,", html_text, re.DOTALL)
    if not list_match:
        list_match = re.search(r"posts:\s*(\[.*?\])", html_text, re.DOTALL)

    candidates = []
    if list_match:
        clean_data = list_match.group(1).replace("void 0", "null")
        post_pattern = re.compile(
            r'\{id:(?P<id>\d+),title:"(?P<title>.*?)",.*?\}' ,
            re.DOTALL,
        )
        candidates = [
            (m.group("id"), m.group("title")) for m in post_pattern.finditer(clean_data)
        ]
    else:
        page_soup = soup or BeautifulSoup(html_text, "html.parser")
        title = page_soup.title.get_text(strip=True) if page_soup.title else "no-title"
        for a in page_soup.find_all("a", href=True):
            m = re.search(r"/economy/(\d+)(?:[/?#]|$)", a["href"])
            if m:
                candidates.append((m.group(1), a.get_text(" ", strip=True)))
        if not candidates:
            snippet = re.sub(r"\s+", " ", page_soup.get_text(" ", strip=True))[:160]
            print(
                f"[다모앙] 게시글 데이터 블록 없음 "
                f"(title={title!r}, len={len(html_text)}, snippet={snippet!r})"
            )
            return

    print(f"총 {len(candidates)}개의 게시글 후보를 발견했습니다.")
    seen_ids = set()
    for p_id, p_title in candidates:
        if p_id in seen_ids:
            continue
        seen_ids.add(p_id)
        if any(kw in p_title for kw in target_keywords):
            print(f"[매칭 확인] {p_title[:20]}...")
            post_url = f"https://damoang.net/economy/{p_id}"
            res = await fetch(post_url, session, allow_playwright=False)
            if res:
                inner_soup = BeautifulSoup(res, "html.parser")
                f_count = 0
                for a in inner_soup.find_all("a", href=True):
                    href = a["href"]
                    if "naver.com" in href:
                        campaign_urls.add(href)
                        f_count += 1
                if f_count > 0:
                    print(f"   => 상세페이지에서 {f_count}개 수집 완료")

    added = len(campaign_urls) - initial_count
    print(f"다모앙 최종 수집 완료: +{added}개")


async def save_naver_campaign_urls(session_db):
    sources = [
        (
            "https://www.clien.net/service/board/jirum?category=1000240",
            process_clien_url,
        ),
        (
            "https://m.ppomppu.co.kr/new/bbs_list.php?id=coupon&extref=1",
            process_ppomppu_url,
        ),
        ("https://damoang.net/economy", process_damoang_url),
        (
            "https://luckyquiz3.blogspot.com/feeds/posts/default/-/기타?alt=rss",
            process_blogspot_rss,
        ),
    ]
    for url, process_func in sources:
        try:
            await process_url(url, None, process_func)
        except Exception as e:
            print(f"{url} - {e}")

    for link in campaign_urls:
        existing_url = session_db.query(CampaignUrl).filter_by(url=link).first()
        if not existing_url:
            session_db.add(CampaignUrl(url=link))


async def fetch_naver_campaign_urls(session_db, nid):
    campaign_links = set()
    candidate_urls = (
        campaign_urls
        if campaign_urls
        else {
            row.url
            for row in session_db.query(CampaignUrl)
            .filter_by(is_available=True)
            .all()
        }
    )
    for link in candidate_urls:
        available_url = (
            session_db.query(CampaignUrl)
            .filter_by(url=link, is_available=True)
            .first()
        )
        if available_url:
            existing_visit = (
                session_db.query(UrlVisit).filter_by(url=link, user_id=nid).first()
            )
            if not existing_visit:
                campaign_links.add(link)
    return campaign_links


if __name__ == "__main__":
    from database import Database

    db = Database()
    with db.get_session() as session_db:
        asyncio.run(save_naver_campaign_urls(session_db))
        session_db.commit()