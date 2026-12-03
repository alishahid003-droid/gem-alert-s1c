"""Decode the revert selector 0x4713c18b captured from the 30M-gas eth_call
replay (14 Nov 2026) -- this is a REAL custom Solidity error selector, not
a generic "out of gas". Identify which error this is."""
from eth_utils import keccak

data_hex = "4713c18b0000000000000000000000000000000000000000000000000000000000000012000000000000000000000000000000000000000000000000000000000000000"
selector = "0x4713c18b"

# Known Uniswap V4 / PoolManager / UniversalRouter custom errors to check against
candidates = [
    "CurrencyNotSettled()",
    "DeltaNotPositive(address)",
    "DeltaNotNegative(address)",
    "InsufficientBalance()",
    "SlippageExceeded()",
    "V4TooLittleReceived(uint256,uint256)",
    "V4TooMuchRequested(uint256,uint256)",
    "NotPoolManager()",
    "ManagerLocked()",
    "PoolNotInitialized()",
    "TickSpacingTooLarge(int24)",
    "TickSpacingTooSmall(int24)",
    "CurrenciesOutOfOrderOrEqual(address,address)",
    "InvalidSqrtPrice(uint160)",
    "SwapAmountCannotBeZero()",
    "ContractLocked()",
    "V4SwapAndSettleNotAllowed()",
    "AmountOutOfRange()",
    "InsufficientAllowance()",
    "InvalidSigner()",
    "SignatureExpired(uint256)",
    "AllowanceExpired(uint256)",
    "InsufficientAllowance(uint256)",
    "ExcessiveInvalidation()",
    "InvalidAmount(uint160)",
    "LengthMismatch()",
    "DeadlinePassed(uint256)",
    "V4InvalidAction(bytes4)",
    "InvalidEthSender()",
    "BalanceTooLow()",
    "UnsafeCast()",
    "SafeCastOverflow()",
    "CurrencyNotSettled(address,int256)",
    "InsufficientToken()",
    "InsufficientETH()",
    "NotAuthorized()",
    "LockFailure()",
]

print(f"Target selector: {selector}\n")
for sig in candidates:
    h = "0x" + keccak(text=sig).hex()[:8]
    match = " <-- MATCH!" if h == selector else ""
    if match:
        print(f"{sig:50s} {h}{match}")

print("\nFull raw data for manual decode if nothing matched above:")
print(data_hex)
