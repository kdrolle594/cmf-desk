"""Start CMF Desk: python run.py  ->  open http://localhost:8765"""
import logging
import sys
import webbrowser

import uvicorn

if __name__ == "__main__":
    debug = "--debug" in sys.argv
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if "--no-browser" not in sys.argv:
        webbrowser.open("http://localhost:8765")
    uvicorn.run("backend.server:app", host="127.0.0.1", port=8765, log_level="info")
