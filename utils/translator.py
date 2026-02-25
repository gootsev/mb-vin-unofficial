import asyncio
import re

from translate import Translator
from loguru import logger

class TranslateOption:
    def __init__(self):
        self.translator = Translator(to_lang='ru', from_lang='de')
        self.translate_lock = asyncio.Semaphore(10)
        self.p_code = re.compile(r"\(.+\)")

    async def translate_text(self, text: str) -> str:
        """Перевод текста с английского на русский"""
        if not text or not isinstance(text, str):
            return text

        async with self.translate_lock:
            try:
                translated = await asyncio.to_thread(
                    self.translator.translate, text
                )

                if translated:
                    result = self.p_code.sub('', translated).strip()
                    if result and not result.startswith("MYMEMORY"):
                        return result
                logger.info(result)
                return text

            except Exception as e:
                logger.error(f"Translation error for '{text}': {e}")
                return text

    async def translate_option(self, option_data: dict) -> dict:
        """Перевод опции автомобиля"""
        if option_data.get('description'):
            rus_value = await self.translate_text(option_data['description'])
            return {**option_data, 'rus_value': rus_value}
        return option_data

    async def translate_options_batch(self, options: list) -> list:
        """Пакетный перевод опций"""
        translated_options = []
        for option in options:
            translated = await self.translate_option(option)
            translated_options.append(translated)
        return translated_options


async def main():
    translator = TranslateOption()
    result = await translator.translate_option(
        {}
    )

if __name__ == "__main__":
    asyncio.run(main())