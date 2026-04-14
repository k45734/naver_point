import asyncio
from playwright.async_api import async_playwright

# 이 UA를 나중에 get_paper.py의 context 생성 시에도 똑같이 넣으세요.
MY_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 16_3 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.3 Mobile/15E148 Safari/604.1"

async def save_naver_session(nid):
    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(headless=False)
            context = await browser.new_context(
                user_agent=MY_UA,
                viewport={'width': 390, 'height': 844} # 아이폰 사이즈 고정
            )
            page = await context.new_page()
            
            await page.goto("https://nid.naver.com/nidlogin.login")
            print(f"[{nid}] 로그인 후 '네이버 페이' 메인 화면까지 이동해주세요.")
            
            # 60초 대기 대신, 특정 요소(예: 로그아웃 버튼이나 내 정보)가 나타날 때까지 대기
            try:
                # 로그인 성공 후 메인 페이지의 특정 요소가 나타날 때까지 최대 2분 대기
                await page.wait_for_selector(".MyView-module__my_info___fB8vG", timeout=120000)
            except:
                print("시간 초과 또는 수동 확인 필요. 현재 상태로 저장을 시도합니다.")

            # 중요: 네이버 페이 포인트 페이지를 한 번 방문해서 쿠키를 확실히 굽습니다.
            await page.goto("https://new-m.pay.naver.com/pcpay")
            await asyncio.sleep(3) 

            # 세션 저장
            await context.storage_state(path=f"{nid}.json")
            print(f"{nid}.json 세션 파일 생성 완료!")
            
            await browser.close()
        except Exception as e:
            print(f"세션 생성 실패: {e}")

if __name__ == '__main__':
    naver_id = input("네이버 ID를 입력하세요: ").strip()
    asyncio.run(save_naver_session(naver_id))