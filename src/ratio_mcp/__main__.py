import sys

if __name__ == "__main__":
    transport = sys.argv[1] if len(sys.argv) > 1 else "stdio"
    if transport == "streamable-http":
        from ratio_mcp.server import create_http_server, http_options

        create_http_server().run("streamable-http", **http_options())
    else:
        from ratio_mcp.server import create_server

        create_server().run()
