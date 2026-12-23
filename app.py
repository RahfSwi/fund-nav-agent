"""python app.py  ->  http://127.0.0.1:8080   (PORT and HOST change them; the container sets HOST=0.0.0.0)"""
import os

import uvicorn

from src.api.app import create_app

app = create_app()

if __name__ == "__main__":
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8080")))
