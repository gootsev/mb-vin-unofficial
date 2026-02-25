import io
import re
from pathlib import Path

from PIL import Image, ImageFile
from loguru import logger



def extract_codes(line: str):
    codes = re.findall(r'\((\d+)\)', line)
    return " ".join(codes)


def crop_and_save(content: bytes, save_path: Path) -> None:
    try:
        pil_img = Image.open(io.BytesIO(content))
        pil_img.load()
        img_width, img_height = pil_img.size

        if img_height > 80:
            pil_img = pil_img.crop((0, 0, img_width, img_height - 80))

        pil_img.save(save_path, format="PNG")
        logger.info(f"Saved cropped image: {save_path}")

    except Exception as e:
        logger.error(f"Failed to crop image: {e}, saving original instead")
        with open(save_path, "wb") as f:
            f.write(content)