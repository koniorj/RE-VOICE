from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    ASR_URL: str = "https://para-manga-tapes-graphical.trycloudflare.com/asr/transcribe"
    TTS_URL: str = "https://alternative-beneath-restaurants-barrel.trycloudflare.com/tts"
    ANTISPOOF_URL: str = "https://seeking-collections-roland-licensed.trycloudflare.com/antispoof/predict"
    LLM_BASE_URL: str = "https://shower-disco-fraction-hunting.trycloudflare.com/v1"
    LLM_API_KEY: str = "reengineer"
    DEFAULT_LLM_MODEL: str = "bielik-7b"

    class Config:
        env_file = ".env"

settings = Settings()