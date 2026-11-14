import re

def extract_property_details(html: str) -> dict:
    """استخراج فیلدهای جزئیات از HTML صفحه ملک تبریز."""
    details = {}

    # الگو: div عنوان (bg-my-light) + div مقدار (text-cool-grey)
    pattern = re.compile(
        r'<div class="[^"]*bg-my-light[^"]*font-bold">([^<]+)</div>'
        r'.*?'
        r'<div class="[^"]*text-cool-grey[^"]*font-bold">(.*?)</div>',
        re.DOTALL
    )

    for match in pattern.finditer(html):
        key = match.group(1).strip()
        # حذف تگ‌های span از مقدار و چسباندن متن‌ها
        raw_value = match.group(2)
        value = re.sub(r'<[^>]+>', ' ', raw_value)
        value = re.sub(r'\s+', ' ', value).strip()
        details[key] = value

    return details


# تست
if __name__ == "__main__":
    import requests
    url = "https://www.melketabriz.com/p/57554"
    r = requests.get(url, timeout=30,
                     headers={"User-Agent": "Mozilla/5.0"},
                     proxies={"http": None, "https": None})
    details = extract_property_details(r.text)
    for k, v in details.items():
        print(f"{k}: {v}")