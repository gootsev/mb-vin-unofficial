class MBVinDecoderError(Exception):
    """Base exception for MBVinDecoder"""
    pass

class CaptchaError(MBVinDecoderError):
    """Captcha related errors"""
    pass

class ParsingError(MBVinDecoderError):
    """HTML parsing errors"""
    pass

class NetworkError(MBVinDecoderError):
    """Network related errors"""
    pass

class MaxRetriesExceededError(MBVinDecoderError):
    """Max retries exceeded"""
    pass