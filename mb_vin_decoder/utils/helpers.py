import random
import re
from typing import Optional

USER_AGENTS = [
    # Realistic, full User-Agent strings (WAFs often block truncated UAs).
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.3 Safari/605.1.15",
]

def get_random_headers(*, user_agent: Optional[str] = None) -> dict:
    """Generate HTTP headers with a realistic User-Agent.

    If `user_agent` is provided, it is used as-is. Otherwise we randomly pick
    from a curated list.
    """
    return {
        "User-Agent": user_agent or random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,image/apng,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    }

def extract_vin_hash_from_url(url: str) -> Optional[str]:
    """Извлечение хэша VIN из URL"""
    pattern = r'/vin/([a-f0-9]+)/'
    match = re.search(pattern, url)
    return match.group(1) if match else None
