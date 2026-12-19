"""Exact-address symbolic memory access."""
class Memory:
    def __init__(self, transport):
        self.transport=transport
    def read(self,symbol):
        item=self.transport.memory_call("memory_read",{"symbol":symbol})
        if item["symbol"]!=symbol: raise ValueError("Alias forbidden")
        return item["text"]
    def write(self,symbol,text):
        self.transport.memory_call("memory_write",{"symbol":symbol,"text":text})
        if self.read(symbol)!=text: raise RuntimeError("Memory verification failed")

    def create(self,symbol,text):
        self.transport.memory_call("memory_create",{"symbol":symbol,"text":text})
        if self.read(symbol)!=text: raise RuntimeError("Memory creation verification failed")
    def replace(self,symbol,before,text):
        import hashlib
        expected=hashlib.sha256(before.encode("utf-8")).hexdigest()
        self.transport.memory_call("memory_replace",{"symbol":symbol,"text":text,"expected_hash":expected})
        if self.read(symbol)!=text: raise RuntimeError("Memory replacement verification failed")
