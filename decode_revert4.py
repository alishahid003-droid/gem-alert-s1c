# data: 0x4713c18b + 2x uint256 (minPrice, price) per V4TooLittleReceivedPerHopSingle(uint256,uint256)
raw = "4713c18b0000000000000000000000000000000000000000000000000000000000000012000000000000000000000000000000000000000000000000000000000000000"
# normalize to even length
if len(raw) % 2:
    raw = raw[:-1] if False else raw  # keep as-is, decode via int() on hex chunks below instead of bytes.fromhex to tolerate odd-length artifacts

body = raw[8:]  # strip selector
print(f"body length: {len(body)} hex chars ({len(body)/2} bytes)")
# split into 32-byte (64 hex char) words, padding if needed
words = [body[i:i+64] for i in range(0, len(body), 64)]
for i, w in enumerate(words):
    w_padded = w.ljust(64, '0')
    val = int(w_padded, 16)
    print(f"word[{i}] = 0x{w_padded}  = {val}")

if len(words) >= 2:
    min_price = int(words[0].ljust(64,'0'), 16)
    price = int(words[1].ljust(64,'0'), 16)
    print(f"\nminPrice = {min_price}")
    print(f"price    = {price}")
    if price > 0:
        print(f"price / minPrice = {price/min_price if min_price else 'N/A'}")
