import asyncio,re,cloudscraper,json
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


# [수정] 기존 fetch 함수를 cloudscraper 기반으로 변경
async def fetch(url, session=None):
    # Cloudflare 우회를 위한 스크래퍼 생성
    scraper = cloudscraper.create_scraper(
        browser={
            'browser': 'chrome',
            'platform': 'windows',
            'mobile': False
        }
    )
    try:
        # 이 한 줄이 핵심입니다. 차단 장벽을 뚫고 HTML을 가져옵니다.
        response = scraper.get(url, timeout=10)
        if response.status_code == 200:
            return response.text
        else:
            print(f"접속 실패 (상태코드: {response.status_code}): {url}")
            return None
    except Exception as e:
        print(f"접속 에러 ({url}): {e}")
        return None
		
import xml.etree.ElementTree as ET

async def process_url(url, session, process_func):
    # RSS 피드 주소인 경우 xml 파서를 사용하여 데이터 누락 방지
    parser = "xml" if "rss" in url.lower() or "feeds" in url.lower() else "html.parser"
    
    response = await fetch(url, session)
    if response:
        soup = BeautifulSoup(response, parser)
        await process_func(url, soup, session)	
	
async def process_blogspot_rss(url, soup, session):
    print(f"\n블로그 RSS 수집 시작 - {datetime.now(seoul_tz).strftime('%Y-%m-%d %H:%M:%S')}")
    initial_count = len(campaign_urls)

    # 제외할 주소 목록
    exclude_list = ["new-m.pay.naver.com/pcpay/eventbenefit", "pay.naver.com/about"]

    # 1. RSS(item) 또는 Atom(entry) 태그 모두 찾기
    items = soup.find_all(['item', 'entry'])
    if not items:
        # 네임스페이스 대응 (태그 이름 뒤쪽만 검사)
        items = soup.find_all(lambda tag: tag.name.split(':')[-1] in ['item', 'entry'])

    print(f"피드에서 찾은 게시글 후보: {len(items)}개")

    for item in items:
        # 본문 내용 추출
        content_tag = item.find(['description', 'content', 'summary'])
        if content_tag:
            content_html = content_tag.text
            # 2. 정규식으로 네이버 링크 싹 긁어오기
            raw_links = re.findall(r'https?://[^\s<>"]+naver\.com[^\s<>"]*', content_html)
            
            for href in raw_links:
                # 제외 목록 체크 및 중복 제거
                if not any(ex in href for ex in exclude_list):
                    campaign_urls.add(href)

    added = len(campaign_urls) - initial_count
    print(f"블로그에서 수집된 URL 수: {added}개")
	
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
	
# 1. 클리앙 (선택자 단순화 및 텍스트 검사 강화)
async def process_clien_url(url, soup, session):
    print(f"클리앙 분석 시작: {url}")
    initial_count = len(campaign_urls)
    base_url = "https://www.clien.net"
    
    # 1. 목록에서 제목과 링크 추출 (data-role 활용)
    items = soup.find_all("a", {"data-role": "list-title-text"})
    
    for a_tag in items:
        # 줄바꿈, 탭 등 지저분한 공백 제거 (로컬 테스트 성공의 핵심)
        title = a_tag.get_text().replace('\n','').replace('\t','').replace('\r','').strip()
        
        # 키워드 필터링
        if any(kw in title for kw in ["네이버", "N페이", "네페", "NPAY", "포인트"]):
            href = a_tag['href']
            full_link = urljoin(base_url, href)
            
            # 2. 상세 페이지 진입
            res = await fetch(full_link, session)
            if res:
                inner_soup = BeautifulSoup(res, "html.parser")
                # 클리앙 본문의 가변적인 클래스 대응
                content = inner_soup.select_one('.post_article') or inner_soup.select_one('.post_content')
                
                if content:
                    for link in content.find_all("a", href=True):
                        raw_href = link["href"]
                        # 네이버 관련 링크만 선별 수집
                        if "naver.com" in raw_href:
                            campaign_urls.add(raw_href)

    added = len(campaign_urls) - initial_count
    print(f"클리앙 수집 완료: +{added}개")

async def process_damoang_url(url, soup, session, session_db=None):
    print(f"\n--- 다모앙 실전 분석 시작 (최신 JSON 추출 방식) ---")
    initial_count = len(campaign_urls)
    
    # [핵심] 클라우드플레어 우회용 스크래퍼 생성
    scraper = cloudscraper.create_scraper()
    
    # 1. HTML 전체 텍스트에서 게시글 데이터가 포함된 스크립트 영역 추출
    # 현재 다모앙은 [{author: "...", title: "..."}] 형태의 배열을 소스에 직접 포함함
    html_text = str(soup)
    
    # 정규식으로 게시글 목록 객체 패턴 탐색
    # author, author_id, id, title 등이 포함된 객체 배열을 찾습니다.
    pattern = r'\[\s*{\s*author:\s*".*?"\s*,\s*author_id:.*?}\s*\]'
    match = re.search(pattern, html_text, re.DOTALL)
    
    if not match:
        print("목록에서 데이터를 추출하지 못했습니다. (사이트 구조 변경 가능성)")
        return

    raw_data = match.group(0)
    
    # 2. 개별 게시글의 id와 title, 그리고 직접 포함된 링크(link1, link2) 추출
    # 상세 페이지를 일일이 들어가지 않아도 link1, link2에 네이버 페이 주소가 있는 경우가 많습니다.
    # 예: id:69875, title:"...", link1:"https://naver.me/..."
    entry_pattern = r'\{id:(\d+),.*?link1:"(.*?)"\s*,\s*link2:"(.*?)"\s*,\s*title:"(.*?)"'
    entries = re.findall(entry_pattern, raw_data)
    
    print(f"목록에서 찾은 데이터 항목: {len(entries)}개")

    for post_id, link1, link2, title in entries:
        full_text = title.strip()
        
        # 키워드 필터링 (네이버, N페이 등 관련글인지 확인)
        is_target = any(kw in full_text for kw in ["네이버", "N페이", "네페", "NPAY", "포인트"])
        
        if is_target:
            print(f"[매칭 확인] 분석 중: {full_text[:20]}...")
            
            # 방법 A: 목록 데이터에 이미 포함된 link1, link2에서 네이버 링크 확인 (속도 최적화)
            found_in_list = False
            for direct_link in [link1, link2]:
                if direct_link and "naver.com" in direct_link:
                    campaign_urls.add(direct_link)
                    found_in_list = True
            
            if found_in_list:
                print(f"   => 목록 데이터에서 네이버 링크 즉시 수집 완료!")
                continue # 상세 페이지 방문 생략 가능

            # 방법 B: 목록에 링크가 없는 경우 상세 페이지 진입 (기존 로직 유지)
            post_url = f"https://damoang.net/economy/{post_id}"
            try:
                res = scraper.get(post_url, timeout=10)
                if res.status_code == 200:
                    inner_soup = BeautifulSoup(res.text, "html.parser")
                    found_links = 0
                    for link in inner_soup.find_all("a", href=True):
                        href = link["href"]
                        if "naver.com" in href:
                            campaign_urls.add(href)
                            found_links += 1
                    if found_links > 0:
                        print(f"   => 상세페이지에서 네이버 링크 {found_links}개 수집 완료!")
            except Exception as e:
                print(f"   => 상세페이지 접속 실패: {e}")

    added = len(campaign_urls) - initial_count
    print(f"다모앙 최종 수집 완료: +{added}개")
	
async def save_naver_campaign_urls(session_db):
    urls = [
        ("https://www.clien.net/service/board/jirum?category=1000240", process_clien_url),
        ("https://m.ppomppu.co.kr/new/bbs_list.php?id=coupon&extref=1", process_ppomppu_url),
        ("https://damoang.net/economy", process_damoang_url),
        ("https://luckyquiz3.blogspot.com/feeds/posts/default/-/기타?alt=rss", process_blogspot_rss)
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
