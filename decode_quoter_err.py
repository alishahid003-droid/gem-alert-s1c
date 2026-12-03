from eth_utils import keccak
target = "0x6190b2b8"

# Common V4Quoter / Quoter errors (real names from Uniswap's v4-periphery lens contracts)
candidates = [
    "QuoteSwap(int128,int128,uint160,uint128,int24)",
    "NotEnoughLiquidity(bytes32)",
    "NotSelf()",
    "UnexpectedCallSuccess()",
    "UnexpectedRevertBytes(bytes)",
    "LockFailure()",
    "InvalidLockAcquiredSender()",
    "PoolNotInitialized()",
    "CurrencyNotSettled()",
]
print(f"Target: {target}\n")
for sig in candidates:
    h = "0x" + keccak(text=sig).hex()[:8]
    m = "  <-- MATCH" if h == target else ""
    print(f"{h}  {sig}{m}")
