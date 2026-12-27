"""
Launch the WMS Simulator FastAPI Web Application via Uvicorn.

Usage:
    python run_web.py
    python run_web.py --host 0.0.0.0 --port 8080
"""

import argparse
import uvicorn


def main():
    parser = argparse.ArgumentParser(description='Run the WMS Simulator Web Application.')
    parser.add_argument('--host', default='127.0.0.1', help='Bind host (default: 127.0.0.1)')
    parser.add_argument('--port', type=int, default=8000, help='Bind port (default: 8000)')
    parser.add_argument('--reload', action='store_true', help='Enable auto-reload for development')
    args = parser.parse_args()

    print(f"Starting WMS Simulator Web App at http://{args.host}:{args.port}")
    print(f"API Swagger Docs available at http://{args.host}:{args.port}/docs")
    uvicorn.run('web.app:app', host=args.host, port=args.port, reload=args.reload)


if __name__ == '__main__':
    main()
