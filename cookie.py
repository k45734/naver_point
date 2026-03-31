import asyncio
from playwright.async_api import async_playwright

async def save_naver_session(nid):
    async with async_playwright() as p:
        try:
            # 1. 브라우저 실행 (눈으로 확인해야 하므로 headless=False)
            browser = await p.chromium.launch(headless=False)
            # 모바일 환경처럼 보이게 설정 (네이버 페이 페이지 최적화)
            context = await browser.new_context(
                user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 16_3 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.3 Mobile/15E148 Safari/604.1"
            )
            page = await context.new_page()
            
            # 2. 네이버 로그인 페이지 접속
            await page.goto("https://nid.naver.com/nidlogin.login")
            print(f"[{nid}] 로그인 후 메인 화면이 나올 때까지 대기하세요 (60초 여유)")
            
            # 3. 사용자가 직접 로그인하고 캡차를 풀 시간을 줍니다.
            # 로그인 완료 후 메인 페이지로 리다이렉트될 때까지 기다리는 로직을 넣으면 더 좋습니다.
            await asyncio.sleep(60) 
            
            # 4. 로그인된 상태(쿠키 + 로컬 스토리지)를 JSON으로 저장
            # 파일명을 '아이디.json'으로 저장하면 기존 get_paper.py 로직과 호환됩니다.
            await context.storage_state(path=f"{nid}.json")
            print(f"{nid}.json 세션 파일 생성 완료!")
            
            await browser.close()
        except Exception as e:
            print(f"세션 생성 실패: {e}")

if __name__ == '__main__':
    naver_id = input("네이버 ID를 입력하세요: ").strip()
    asyncio.run(save_naver_session(naver_id))