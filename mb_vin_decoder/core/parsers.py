import asyncio
from pathlib import Path

from bs4 import BeautifulSoup
import re
from urllib.parse import urljoin
from typing import Dict, List, Optional
from loguru import logger
import aiohttp

from utils.tools import crop_and_save
from ..models.vehicle_data import VehicleOptions, VehicleImages
from ..models.exceptions import ParsingError
from ..utils.helpers import get_random_headers

class BaseParser:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        vin_hash: Optional[str] = None,
        *,
        headers: Optional[dict] = None,
        proxy_url: Optional[str] = None,
        proxy_auth: Optional[aiohttp.BasicAuth] = None,
    ):
        self.session = session
        self.base_url = base_url
        self.vin_hash = vin_hash
        # Use consistent headers across the whole decode flow. Some WAFs bind
        # reCAPTCHA validation to request fingerprint (UA, Accept-Language).
        self.headers = headers or get_random_headers()
        self.proxy_url = proxy_url
        self.proxy_auth = proxy_auth

    async def _get_page_content(self, url: str) -> Optional[str]:
        """Получение содержимого страницы"""
        try:
            async with self.session.get(
                url,
                headers=self.headers,
                proxy=self.proxy_url,
                proxy_auth=self.proxy_auth,
                ssl=False,
            ) as response:
                if response.status == 200:
                    return await response.text()
                return None
        except Exception as e:
            raise ParsingError(f"Error getting page content: {e}")

class MainPageParser(BaseParser):
    async def parse(self, result_url: str) -> Dict[str, str]:
        """Парсинг основной страницы с результатами"""
        html = await self._get_page_content(result_url)
        if not html:
            return {}

        try:
            soup = BeautifulSoup(html, 'html.parser')
            result_data = {}

            table = soup.find('table', class_='table-striped')
            if table:
                rows = table.find_all('tr')
                for row in rows:
                    th = row.find('th')
                    td = row.find('td')
                    if th and td:
                        key = th.get_text(strip=True)
                        value = td.get_text(strip=True)
                        result_data[key] = value

            # Дополнительная информация
            title = soup.find('title')
            if title:
                result_data['title'] = title.get_text(strip=True)

            model_h2 = soup.find('h2').find('a')
            if model_h2:
                result_data['model'] = model_h2.get_text(strip=True)

            # Извлекаем VIN из заголовка
            h4_element = soup.find('h4', class_='engraved')
            if h4_element:
                vin_text = h4_element.get_text(strip=True)
                result_data['vin'] = vin_text
            result_data['url_uuid'] = result_url
            return result_data

        except Exception as e:
            raise ParsingError(f"Error parsing main page: {e}")


class OptionsParser(BaseParser):
    async def parse(self) -> List[VehicleOptions]:
        """Парсинг страницы с опциями"""
        if not self.vin_hash:
            return []

        options_url = f"{self.base_url}/vin/{self.vin_hash}/options/"
        html = await self._get_page_content(options_url)
        if not html:
            return []

        try:
            soup = BeautifulSoup(html, 'html.parser')
            options_data = []

            table = soup.find('table', class_='table-striped')
            if table:
                rows = table.find_all('tr')
                for row in rows:
                    if row.find('a', href=re.compile(r'carvertical')):
                        continue

                    td_elements = row.find_all('td')
                    # logger.info(f"Parsing options data: {td_elements}")
                    if len(td_elements) >= 2:
                        code_td = td_elements[0]
                        desc_td = td_elements[1]

                        code = None
                        strong_tag = desc_td.find('b')
                        if strong_tag:
                            code = strong_tag.get_text(strip=True)
                            strong_tag.extract()

                        for br in desc_td.find_all('br'):
                            br.replace_with(' ')

                        description = desc_td.get_text(strip=True) if desc_td else None

                        if code:
                            options_data.append(VehicleOptions(
                                code=code,
                                description=description if description else None
                            ))
            # logger.info(f"Parsed options: {len(options_data)} \n {options_data=}")
            return options_data

        except Exception as e:
            raise ParsingError(f"Error parsing options page: {e}")

class ImagesParser(BaseParser):
    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        vin_hash: Optional[str] = None,
        vin: str = None,
        *,
        headers: Optional[dict] = None,
        proxy_url: Optional[str] = None,
        proxy_auth: Optional[aiohttp.BasicAuth] = None,
    ):
        super().__init__(
            session,
            base_url,
            vin_hash,
            headers=headers,
            proxy_url=proxy_url,
            proxy_auth=proxy_auth,
        )
        self.vin = vin

    async def parse(self) -> VehicleImages:
        """Парсинг страницы с изображениями"""
        if not self.vin_hash:
            return VehicleImages()

        images_url = f"{self.base_url}/vin/{self.vin_hash}/images/"
        html = await self._get_page_content(images_url)
        if not html:
            return VehicleImages()

        try:
            soup = BeautifulSoup(html, 'html.parser')
            images_data = VehicleImages()
            save_dir = Path("static") / self.vin.lower()
            save_dir.mkdir(parents=True, exist_ok=True)

            ext_img = soup.find('img', {'alt': re.compile(r'Exterior', re.IGNORECASE)})
            if ext_img and ext_img.get('src'):
                ext_url = urljoin(self.base_url, ext_img['src'])
                images_data.exterior.append(ext_url)

                await self._download_image(ext_url, save_dir / "exterior.png")

            int_img = soup.find('img', {'alt': re.compile(r'Interior', re.IGNORECASE)})
            if int_img and int_img.get('src'):
                int_url = urljoin(self.base_url, int_img['src'])
                images_data.interior.append(int_url)

                await self._download_image(int_url, save_dir / "interior.png")

            return images_data

        except Exception as e:
            raise ParsingError(f"Error parsing images page: {e}")

    async def _download_image(self, url: str, save_path: Path):
        async with self.session.get(
            url,
            headers=self.headers,
            proxy=self.proxy_url,
            proxy_auth=self.proxy_auth,
            ssl=False,
        ) as resp:
            if resp.status == 200:
                content = await resp.read()
                size = len(content)
                logger.info(
                    f"Downloaded {url} -> {size} bytes, Content-Type: {resp.headers.get('Content-Type')}"
                )

                if size < 1024:
                    logger.warning(f"Skipping {url}, content too small ({size} bytes)")
                    return

                try:
                    from PIL import Image
                    import io
                    Image.open(io.BytesIO(content)).verify()
                except Exception as e:
                    logger.error(f"Invalid image from {url}: {e}")
                    return

                await asyncio.to_thread(crop_and_save, content, save_path)

            else:
                logger.error(f"Failed to download {url}: {resp.status}")
