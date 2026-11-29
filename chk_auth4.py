import mcp.server.fastmcp as f, os, glob
for root,_,fs in os.walk(os.path.dirname(f.__file__)):
    for fn in fs:
        if fn.endswith(".py"):
            p=os.path.join(root,fn)
            if "auth" in open(p).read():
                print(p)
