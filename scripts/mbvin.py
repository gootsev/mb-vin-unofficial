import asyncio
import json
from loguru import logger

from mb_vin_decoder.core.decoder import MBVinDecoder
from utils.logger import setup_logger


async def main():
    setup_logger("INFO")

    vin = "4JGFD5KB2RB190181"

    try:
        async with MBVinDecoder() as decoder:
            result = await decoder.decode_vin(vin)

            if result:
                logger.success("VIN decoding successful!")

                result_dict = result.to_dict()

                print("\n=== MAIN INFO ===")
                for key, value in result_dict['main_info'].items():
                    print(f"{key}: {value}")

                print("\n=== OPTIONS ===")
                if result_dict['options']:
                    for option in result_dict['options']:
                        print(f"{option['code']}: {option['description']}")
                else:
                    print("No options found")

                print("\n=== IMAGES ===")
                if result_dict['images']:
                    print("Exterior images:", result_dict['images']['exterior'])
                    print("Interior images:", result_dict['images']['interior'])
                else:
                    print("No images found")

                # with open(f"{vin}_result.json", "w", encoding="utf-8") as f:
                #     json.dump(result_dict, f, indent=2, ensure_ascii=False)
                # print(f"\nData saved to {vin}_result.json")

            else:
                print("Failed to decode VIN")

    except Exception as e:
        logger.error(f"Fatal error: {e}")


if __name__ == "__main__":
    asyncio.run(main())