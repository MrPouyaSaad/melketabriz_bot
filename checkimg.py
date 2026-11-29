import sys
sys.path.insert(0, "/opt/advisor24/production/current")
from bot.api_client import fetch_property_by_code, fetch_images_by_code
p = fetch_property_by_code("61357")
print("property images:", p.get("images") if isinstance(p, dict) else p)
imgs = fetch_images_by_code("61357")
print("fetch_images count:", len(imgs) if isinstance(imgs, list) else imgs)
