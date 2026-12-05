![STURKTURA](data/images/image.png)

![PODLACZANIE_AGENTA](data/images/image1.png)

ZALEZNOSCI:
pip install fastapi uvicorn python-multipart requests openai pydantic-settings

WŁĄCZANIE PROJEKTU:
$env:PYTHONPATH="src"; uvicorn revoice.server:app --reload --port 8000

http://localhost:8000 – widzisz panel testowy z mikrofonem, polem tekstowym i podglądem JSON-a bankowego.

http://localhost:8000/docs – automatyczna dokumentacja Swagger UI, gdzie każdy z zespołu może klikać i testować endpointy.

UZASADNIENIE SKALOWALNOŚCI:
