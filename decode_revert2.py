from eth_utils import keccak

target = "0x4713c18b"

# Every error name pulled DIRECTLY from the real, verified PoolManager ABI
# just fetched from Blockscout (0x8366a39CC670B4001A1121B8F6A443A643e40951),
# with their REAL argument types from that same ABI -- no guessing.
real_poolmanager_errors = [
    "AlreadyUnlocked()",
    "CurrenciesOutOfOrderOrEqual(address,address)",
    "CurrencyNotSettled()",
    "DelegateCallNotAllowed()",
    "InvalidCaller()",
    "ManagerLocked()",
    "MustClearExactPositiveDelta()",
    "NonzeroNativeValue()",
    "PoolNotInitialized()",
    "ProtocolFeeCurrencySynced()",
    "ProtocolFeeTooLarge(uint24)",
    "SwapAmountCannotBeZero()",
    "TickSpacingTooLarge(int24)",
    "TickSpacingTooSmall(int24)",
    "UnauthorizedDynamicLPFeeUpdate()",
    # from additional_sources libraries bundled into this same contract:
    "CannotUpdateEmptyPosition()",          # Position.sol
    "WrappedError(address,bytes4,bytes,bytes)",  # CustomRevert.sol
    "NativeTransferFailed()",               # Currency.sol
    "ERC20TransferFailed()",                # Currency.sol
    "TickMisaligned(int24,int24)",          # TickBitmap.sol
]

print(f"Target: {target}\n")
found = False
for sig in real_poolmanager_errors:
    h = "0x" + keccak(text=sig).hex()[:8]
    marker = "  <-- MATCH!!!" if h == target else ""
    if marker:
        found = True
    print(f"{h}  {sig}{marker}")

if not found:
    print(f"\nNo match among PoolManager's own real errors.")
    print("This selector belongs to a DIFFERENT contract -- likely UniversalRouter,")
    print("Permit2, or a V4Router periphery/library error not in PoolManager's own ABI.")
