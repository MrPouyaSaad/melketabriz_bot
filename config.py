# config.py
import os
from dotenv import load_dotenv
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
BALE_TOKEN = os.getenv("BALE_TOKEN", "1709706819:pyBuRXrfh7cPtMcsE8SDFk8pc5QaucHEbqA")
API_BASE_URL = os.getenv("API_BASE_URL", "https://arus-api.melketabriz.ir/api/apu")
IMAGE_PROXY = os.getenv("IMAGE_PROXY", "https://www.melketabriz.com/api/image-proxy")
CDN_BASE = os.getenv("CDN_BASE", "https://cdn.obizim.ir")
IMAGES_DIR = os.getenv("IMAGES_DIR", "downloaded_images")
ADMIN_CHAT_IDS = [460550453,1879821499]  # erfan
