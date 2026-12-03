from eth_utils import keccak

sel = "0x" + keccak(text="QuoteSwap(uint256)").hex()[:8]
print(f"QuoteSwap(uint256) selector = {sel}  (target was 0x6190b2b8)")

# full raw revert data from Ali's screenshot:
raw = "6190b2b80000000000000000000000000000000000000000000000000000000000000020000000000000000000000000000000000000000000000000000000000000000247a5ed7347be913be7a89f702d0de1469ae2a9a46eb05798442d4ab5e5487e89640abb51d00000000000000000000000000000000000000000000000000000000000000000"

# This is actually the OUTER UnexpectedRevertBytes(bytes revertData) wrapper most likely,
# since the quoter's own internal call reverted with QuoteSwap, and the OUTER eth_call
# to quoteExactInputSingle() catches it and might re-wrap. Let's just decode the raw words.
body = raw[8:]
words = [body[i:i+64].ljust(64,'0') for i in range(0, len(body), 64)]
for i, w in enumerate(words):
    print(f"word[{i}] = 0x{w} = {int(w,16)}")
