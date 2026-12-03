from eth_utils import keccak

target = "0x4713c18b"

# Every error pulled DIRECTLY from UniversalRouter's real verified ABI
# (0x8876789976dEcBfCbBbe364623C63652db8C0904), real arg types, no guessing.
real_router_errors = [
    "AddressEmptyCode(address)",
    "AddressInsufficientBalance(address)",
    "BalanceTooLow()",
    "ContractLocked()",
    "DeltaNotNegative(address)",
    "DeltaNotPositive(address)",
    "ECDSAInvalidSignature()",
    "ECDSAInvalidSignatureLength(uint256)",
    "ECDSAInvalidSignatureS(bytes32)",
    "ETHNotAccepted()",
    "ExecutionFailed(uint256,bytes)",
    "FailedInnerCall()",
    "FromAddressIsNotOwner()",
    "InputLengthMismatch()",
    "InsufficientBalance()",
    "InsufficientETH()",
    "InsufficientToken()",
    "InvalidAction(bytes4)",
    "InvalidBips()",
    "InvalidCommandType(uint256)",
    "InvalidEthSender()",
    "InvalidHopPriceLength()",
    "InvalidPath()",
    "InvalidPortion()",
    "InvalidReserves()",
    "InvalidShortString()",
    "LengthMismatch()",
    "NonceAlreadyUsed()",
    "NotAuthorizedForToken(uint256)",
    "NotPoolManager()",
    "OnlyMintAllowed()",
    "SafeERC20FailedOperation(address)",
    "SliceOutOfBounds()",
    "StringTooLong(string)",
    "TransactionDeadlinePassed()",
    "UnsafeCast()",
    "UnsupportedAction(uint256)",
    "V2InvalidHopPriceLength()",
    "V2InvalidPath()",
    "V2TooLittleReceived()",
    "V2TooLittleReceivedPerHop(uint256,uint256,uint256)",
    "V2TooMuchRequested()",
    "V3HopPriceAndPathLengthMismatch()",
    "V3InvalidAmountOut()",
    "V3InvalidCaller()",
    "V3InvalidSwap()",
    "V3TooLittleReceived()",
    "V3TooLittleReceivedPerHop(uint256,uint256,uint256)",
    "V3TooMuchRequested()",
    "V3TooMuchRequestedPerHop(uint256,uint256,uint256)",
    "V4TooLittleReceived(uint256,uint256)",
    "V4TooLittleReceivedPerHop(uint256,uint256,uint256)",
    "V4TooLittleReceivedPerHopSingle(uint256,uint256)",
    "V4TooMuchRequested(uint256,uint256)",
    "V4TooMuchRequestedPerHop(uint256,uint256,uint256)",
    "V4TooMuchRequestedPerHopSingle(uint256,uint256)",
]

print(f"Target: {target}\n")
found = False
for sig in real_router_errors:
    h = "0x" + keccak(text=sig).hex()[:8]
    marker = "  <-- MATCH!!!" if h == target else ""
    if marker:
        found = True
    print(f"{h}  {sig}{marker}")

if not found:
    print(f"\nStill no match. Must be from an imported library not yet checked")
    print("(Permit2, SafeCast variants, or a periphery lib bundled in additional_sources).")
