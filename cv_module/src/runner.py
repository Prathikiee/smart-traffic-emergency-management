"""CLI placeholder entrypoint for cv_module."""

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="CV Traffic Density Runner (Scaffold)")
    parser.add_argument("--source", default="0", help="Video file path, RTSP URL, or camera index")
    parser.add_argument("--intersection", default="INT-01", help="Target canonical intersection ID")
    parser.add_argument("--backend-url", default="http://localhost:8000", help="FastAPI base URL")
    args = parser.parse_args()
    print(
        f"[cv_module] Scaffold ready. source={args.source}, "
        f"intersection={args.intersection}, backend={args.backend_url}"
    )


if __name__ == "__main__":
    main()
