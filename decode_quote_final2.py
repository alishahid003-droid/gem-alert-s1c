from eth_utils import keccak
from eth_abi import decode as abi_decode

target = "0x6190b2b8"
sel = "0x" + keccak(text="UnexpectedRevertBytes(bytes)").hex()[:8]
print(f"UnexpectedRevertBytes(bytes) selector = {sel}  (target {target})  match={sel==target}")

raw_hex = "6190b2b80000000000000000000000000000000000000000000000000000000000000020000000000000000000000000000000000000000000000000000000000000000247a5ed7347be913be7a89f702d0de1469ae2a9a46eb05798442d4ab5e5487e89640abb51d00000000000000000000000000000000000000000000000000000000000000000"
raw_hex = raw_hex[8:]  # strip outer selector
# pad to even length / multiple of 64 just in case of a copy artifact
while len(raw_hex) % 64 != 0:
    raw_hex += "0"
raw_bytes = bytes.fromhex(raw_hex)

decoded = abi_decode(["bytes"], raw_bytes)
inner = decoded[0]
print(f"\ninner revertData ({len(inner)} bytes): 0x{inner.hex()}")

if len(inner) >= 4:
    inner_selector = "0x" + inner[:4].hex()
    print(f"inner selector: {inner_selector}")
    # check against QuoteSwap(uint256) real selector
    qs_sel = "0x" + keccak(text="QuoteSwap(uint256)").hex()[:8]
    print(f"QuoteSwap(uint256) selector: {qs_sel}  match={inner_selector==qs_sel}")
    if inner_selector == qs_sel and len(inner) >= 36:
        amount = int.from_bytes(inner[4:36], "big")
        print(f"\n*** REAL QUOTED amountOut = {amount} raw units ***")
