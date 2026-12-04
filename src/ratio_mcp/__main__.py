import sys

USAGE = """usage: python -m ratio_mcp [stdio | streamable-http]

  stdio             (default) serve over stdin/stdout
  streamable-http   serve /mcp (Bearer RATIO_MCP_SECRET); requires RATIO_MCP_SECRET
                    (>= 32 chars); /<secret>/mcp only if RATIO_MCP_ALLOW_PATH_SECRET=1; bind via RATIO_MCP_HOST / RATIO_MCP_PORT
"""


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    transport = argv[0] if argv else "stdio"
    if transport in ("-h", "--help"):
        print(USAGE)
        return 0
    if transport == "streamable-http":
        import uvicorn

        from ratio_mcp.server import create_http_app, http_options

        try:
            app = create_http_app()
        except RuntimeError as exc:
            print(f"ratio-mcp: {exc}", file=sys.stderr)
            return 1
        options = http_options()
        # Access log off (it would record the secret-bearing path); no Server header.
        uvicorn.run(
            app, host=options["host"], port=options["port"], access_log=False, server_header=False
        )
        return 0
    if transport == "stdio":
        from ratio_mcp.server import create_server

        create_server().run()
        return 0
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
