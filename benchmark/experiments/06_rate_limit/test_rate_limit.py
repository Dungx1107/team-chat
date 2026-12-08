import asyncio
import time
import aiohttp
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE_URL = "http://localhost:8000"
NGINX_URL = "https://localhost"
EMAIL = "user1@example.com"
PASSWORD = "password123"
ROOM_ID = 1


async def login(session):
    print("Đang đăng nhập...")
    async with session.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}) as res:
        data = await res.json()
        print("✅ Đăng nhập thành công.\n")
        return data["access_token"]


async def send_chat(session, token, i):
    try:
        async with session.post(
                f"{BASE_URL}/api/rooms/{ROOM_ID}/messages",
                json={"content": f"Spam {i}"},
                headers={"Authorization": f"Bearer {token}"},
                timeout=10
        ) as res:
            return res.status
    except:
        return 0


async def test_chat_spam(session, token):
    print("=" * 50)
    print("KỊCH BẢN 1: SPAM CHAT (60 tin/phút)")
    print("=" * 50)

    # Không cần xóa Redis bằng tay nữa, code đã tự xử lý
    start_time = time.time()
    results = []

    for batch in range(7):
        tasks = [send_chat(session, token, batch * 10 + i) for i in range(1, 11)]
        batch_results = await asyncio.gather(*tasks)
        results.extend(batch_results)
        await asyncio.sleep(0.1)

    elapsed = time.time() - start_time
    success = results.count(201)
    blocked = results.count(429)

    print(f"-> Thời gian: {elapsed:.2f}s")
    print(f"-> KẾT QUẢ: {success} thành công, {blocked} bị chặn")
    if success == 60 and blocked == 10:
        print("✅ ĐẠT\n")
    else:
        print("❌ KHÔNG ĐẠT (Có thể do DB Supabase bị nghẽn)\n")


async def test_upload_spam(session, token):
    print("=" * 50)
    print("KỊCH BẢN 2: SPAM UPLOAD (50MB/5 phút)")
    print("=" * 50)

    file_data = b'\x00' * (15 * 1024 * 1024)
    success = 0
    blocked = 0

    for i in range(1, 5):
        print(f"  Đang gửi File {i} (15MB)...", end=" ", flush=True)
        data = aiohttp.FormData()
        data.add_field('file', file_data, filename=f'test_{i}.bin')

        async with session.post(
                f"{BASE_URL}/api/rooms/{ROOM_ID}/messages/upload",
                data=data,
                headers={"Authorization": f"Bearer {token}"},
                timeout=30
        ) as res:
            if res.status == 201:
                success += 1
                print("Thành công (201)")
            elif res.status == 429:
                blocked += 1
                print("Bị chặn (429)")
            else:
                print(f"Lỗi {res.status}")
        await asyncio.sleep(1)

    print(f"-> KẾT QUẢ: {success} qua, {blocked} chặn")
    if success == 3 and blocked == 1:
        print("✅ ĐẠT\n")
    else:
        print("❌ KHÔNG ĐẠT\n")


async def test_login_spam(session):
    print("=" * 50)
    print("KỊCH BẢN 3: SPAM LOGIN (Nginx)")
    print("=" * 50)

    success = 0
    blocked = 0

    for i in range(1, 41):
        async with session.post(f"{NGINX_URL}/api/auth/login", json={"email": "hacker@test.com", "password": "wrong"},
                                ssl=False) as res:
            if res.status == 401:
                success += 1
            elif res.status == 429:
                blocked += 1

    print(f"-> KẾT QUẢ: {success} lọt qua, {blocked} bị chặn")
    if blocked > 0:
        print("✅ ĐẠT\n")
    else:
        print("❌ KHÔNG ĐẠT (Hãy chắc chắn bạn gọi qua cổng 443)\n")


async def main():
    connector = aiohttp.TCPConnector(limit=20)
    async with aiohttp.ClientSession(connector=connector) as session:
        token = await login(session)
        await test_chat_spam(session, token)
        await test_upload_spam(session, token)
        await test_login_spam(session)


if __name__ == "__main__":
    asyncio.run(main())