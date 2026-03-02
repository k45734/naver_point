import asyncio,re
import pytz
import random
from aiohttp import ClientSession
from urllib.parse import urljoin
from models import UrlVisit, CampaignUrl
from bs4 import BeautifulSoup
from datetime import datetime

campaign_urls = set()
seoul_tz = pytz.timezone('Asia/Seoul')


def get_ua():
    uastrings = [
        "Mozilla/5.0 (Linux; Android 12; SM-S901B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/101.0.4951.61 Mobile Safari/537.36",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 15_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.5 Mobile/15E148 Safari/604.1",
        "Mozilla/5.0 (Linux; Android 11; Redmi Note 8 Pro) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/100.0.4896.127 Mobile Safari/537.36",
        "Mozilla/5.0 (Linux; Android 13; Pixel 7 Pro) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/110.0.5481.153 Mobile Safari/537.36",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_3_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.3 Mobile/15E148 Safari/604.1",
        "Mozilla/5.0 (Linux; Android 10; M2006C3LG) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.5112.97 Mobile Safari/537.36",
        "Mozilla/5.0 (Linux; Android 12; SM-G991B) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/19.0 Chrome/102.0.5005.125 Mobile Safari/537.36",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 15_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/103.0.5060.63 Mobile/15E148 Safari/604.1",
        "Mozilla/5.0 (Linux; Android 11; Lenovo TB-J606F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/99.0.4844.88 Safari/537.36",
    ]
    return random.choice(uastrings)


async def fetch(url, session):
    headers = {'User-Agent': get_ua()}
    async with session.get(url, headers=headers) as response:
        return await response.text(errors="ignore")


async def process_url(url, session, process_func):
    response = await fetch(url, session)
    soup = BeautifulSoup(response, "html.parser")
    await process_func(url, soup, session)

async def process_ppomppu_url(url, soup, session):
    print("뽐뿌 URL 수집 시작 - " + datetime.now(seoul_tz).strftime('%Y-%m-%d %H:%M:%S'))
    initial_count = len(campaign_urls)
    base_url = "https://m.ppomppu.co.kr"
    naver_links = []
    for a_tag in soup.find_all('a', href=True):
        if '네이버페이' in a_tag.text:
            naver_links.append(a_tag['href'])

    for link in naver_links:
        full_link = urljoin(base_url, link)
        res = await fetch(full_link, session)
        try:
            inner_soup = BeautifulSoup(res, "html.parser")
        except Exception as e:
            print(f"{full_link} - {e}")
            continue
        for a_tag in inner_soup.find_all("a", class_="noeffect", href=True):
            if a_tag["href"].startswith("https://s.ppomppu.co.kr?idno=coupon"):
                if len(a_tag["href"]) > 40:
                    campaign_urls.add(a_tag["href"])
    added_count = len(campaign_urls) - initial_count
    print(f"뽐뿌에서 수집된 URL 수: {added_count}")
    print("뽐뿌 URL 수집 종료 - " + datetime.now(seoul_tz).strftime('%Y-%m-%d %H:%M:%S'))
	
# 1. 클리앙 수집 (분석하신 span.list_subject > a 구조 반영)
async def process_clien_url(url, soup, session):
    print("클리앙 수집 시작...")
    initial_count = len(campaign_urls)
    base_url = "https://www.clien.net"
    
    # span.list_subject 안에 있는 a 태그를 정확히 순회
    items = soup.select('span.list_subject a[data-role="list-title-text"]')
    
    for a_tag in items:
        title = a_tag.get_text(strip=True)
        # 키워드 필터링
        if any(kw in title for kw in ["네이버", "N페이", "네페", "NPAY", "포인트"]):
            href = a_tag['href']
            full_link = urljoin(base_url, href)
            
            # 상세 페이지 진입 (뽐뿌 방식)
            res = await fetch(full_link, session)
            if not res: continue
            inner_soup = BeautifulSoup(res, "html.parser")
            
            # 본문(post_content) 내 네이버 링크 추출
            content = inner_soup.select_one('.post_content')
            if content:
                for link in content.find_all("a", href=True):
                    if "naver.com" in link["href"]:
                        campaign_urls.add(link["href"])

    print(f"클리앙에서 수집된 URL 수: {len(campaign_urls) - initial_count}")

# 2. 다모앙 수집 (보내주신 da-article-link 구조 반영)
async def process_damoang_url(url, soup, session):
    print("다모앙 수집 시작...")
    initial_count = len(campaign_urls)
    
    # 다모앙은 a 태그 자체가 제목 클래스를 가짐
    items = soup.select('a.da-article-link')
    
    for a_tag in items:
        # title 속성이나 내부 텍스트 모두 검사
        title = a_tag.get('title', '') or a_tag.get_text(strip=True)
        if any(kw in title for kw in ["네이버", "N페이", "네페", "NPAY"]):
            post_url = a_tag['href']
            
            # 상세 페이지 진입
            res = await fetch(post_url, session)
            if not res: continue
            inner_soup = BeautifulSoup(res, "html.parser")
            
            # 다모앙 본문 내 네이버 링크 추출
            for link in inner_soup.find_all("a", href=True):
                if "naver.com" in link["href"]:
                    campaign_urls.add(link["href"])

    print(f"다모앙에서 수집된 URL 수: {len(campaign_urls) - initial_count}")
		
async def save_naver_campaign_urls(session_db):
    urls = [
        ("https://www.clien.net/service/board/jirum?category=1000240", process_clien_url),
        ("https://m.ppomppu.co.kr/new/bbs_list.php?id=coupon&extref=1", process_ppomppu_url),
        ("https://damoang.net/economy", process_damoang_url)
    ]
    async with ClientSession() as session:
        for url, process_func in urls:
            try:
                await process_url(url, session, process_func)
            except Exception as e:
                print(f"{url} - {e}")
    for link in campaign_urls:
        existing_url = session_db.query(CampaignUrl).filter_by(url=link).first()
        if not existing_url:
            session_db.add(CampaignUrl(url=link))


async def fetch_naver_campaign_urls(session_db, nid):
    campaign_links = set()
    for link in campaign_urls:
        available_url = session_db.query(CampaignUrl).filter_by(url=link, is_available=True).first()
        if available_url:
            existing_visit = session_db.query(UrlVisit).filter_by(url=link, user_id=nid).first()
            if not existing_visit:
                campaign_links.add(link)
    return campaign_links


if __name__ == '__main__':
    from database import Database

    db = Database()
    with db.get_session() as session_db:
        asyncio.run(save_naver_campaign_urls(session_db))
        session_db.commit()
