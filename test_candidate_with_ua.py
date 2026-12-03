"""Re-test the nodeflare.app candidate now that utils/http.py sends a real
User-Agent -- the earlier 403 on this candidate may have been the SAME
bot-filter issue, not a dead/broken endpoint."""
from utils.http import post_json

URL = "https://rpc.nodeflare.app/robinhood/public"
payload = {"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []}
resp = post_json(URL, json=payload, timeout=10)
print(resp)
