from eth_utils import keccak

target = "0x6190b2b8"

candidates = [
    "QuoteSwap(bytes)",
    "UnexpectedRevertBytes(bytes)",
    "QuoteSwapSingle(uint256)",
    "QuoteSwapError(bytes32,uint256)",
]
for sig in candidates:
    h = "0x" + keccak(text=sig).hex()[:8]
    print(f"{h}  {sig}" + ("  <-- MATCH" if h == target else ""))
