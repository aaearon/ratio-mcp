import sys

if __name__ == "__main__":
    transport = sys.argv[1] if len(sys.argv) > 1 else "stdio"
    if transport == "streamable-http+oauth":
        from ratio_mcp.server import create_remote_server

        create_remote_server().run("streamable-http")
    elif transport == "streamable-http":
        from ratio_mcp.server import create_http_server

        create_http_server().run("streamable-http")
    else:
        from ratio_mcp.server import create_server

        create_server().run()
