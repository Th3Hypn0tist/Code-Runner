"""Conservative source mutation policy."""
import ast
def check(path,before,after):
    if before and len(after)<len(before)*0.8:
        raise ValueError("Destructive shrink rejected")
    if path.endswith(".py"):
        ast.parse(after,filename=path)
    if not after.strip(): raise ValueError("Empty file rejected")
