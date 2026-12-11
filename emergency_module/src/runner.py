"""CLI placeholder entrypoint for emergency_module."""

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="Emergency Routing & V2V Runner (Scaffold)")
    parser.add_argument("--backend-url", default="http://localhost:8000", help="FastAPI base URL")
    args = parser.parse_args()
    print(f"[emergency_module] Scaffold ready. backend={args.backend_url}")


if __name__ == "__main__":
    main()
