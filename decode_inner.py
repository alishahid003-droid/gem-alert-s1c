from eth_utils import keccak
target = "0x7a5ed734"

candidates = [
    "NotEnoughLiquidity(bytes32)",
    "PoolNotInitialized()",
    "NotSelf()",
    "NotPoolManager()",
]
for sig in candidates:
    h = "0x" + keccak(text=sig).hex()[:8]
    print(f"{h}  {sig}" + ("  <-- MATCH" if h == target else ""))
