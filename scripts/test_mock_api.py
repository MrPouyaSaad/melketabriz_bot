import requests
import re

s = requests.Session()
r = s.get('http://127.0.0.1:8002/login', timeout=5)
print('Login page:', r.status_code)

csrf_match = re.search(r'name="csrf_token" value="([^"]+)"', r.text)
if csrf_match:
    csrf = csrf_match.group(1)
    print('CSRF token found:', csrf[:20])

    r2 = s.post('http://127.0.0.1:8002/login', data={
        'username': 'smoke-admin',
        'password': 'test-admin-123',
        'csrf_token': csrf,
        'remember_me': 'false'
    }, timeout=5)
    print('Login status:', r2.status_code)
    print('Redirect to:', r2.headers.get('location', 'none'))

    r3 = s.post('http://127.0.0.1:8002/api/admin/ai-chat/reporter/token', data={
        'token': 'test-token-12345',
        'csrf_token': csrf
    }, timeout=5)
    print('Token registration status:', r3.status_code)
    print('Redirect to:', r3.headers.get('location', 'none'))
else:
    print('CSRF token not found in login page')
