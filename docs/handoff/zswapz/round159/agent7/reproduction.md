# Reproduction (rootless, no device)

Fetch exact GitHub Actions artifact 15863976313 and pinned tests/tools/round159-restore-joined-source.py from assignment commit f17fb7623a61dd292d8832f614b017b9c5a0ce21. Direct raw URL DNS failed; GitHub connector supplied exact helper text and ZIP.

    sha256sum github-actions-artifact-15863976313.zip
    git hash-object restore.py
    python3 -B restore.py github-actions-artifact-15863976313.zip NEW_DIRECTORY
    sha256sum NEW_DIRECTORY/manifest.json NEW_DIRECTORY/receipts/original.config

Expected identities in source-identities.json; restore output R158_JOINED_SOURCE_VERIFIED 150 3632124.
From restored directory:

    find product -type f | wc -l
    find linux -type f | wc -l
    rg -n 'swapz_cooperative_resources_register|swapz_cooperative_resources_unregister' product
    rg -n 'swapz_cooperative_stage\(|swapz_cooperative_settle\(' --glob '!*.json' .
    rg -n 'round098|zswap-cooperative|swapz-mm-receipts|zswap' linux/mm/Makefile
    cat product/src/kernel/Makefile linux/mm/round098-swapz/Makefile

From handoff:

    sha256sum -c SHA256SUMS
    python3 -B test-check-receipt.py

Tests generate in-memory fixture objects only; never label physical evidence. For a future independently authenticated private regular receipt file only:

    python3 -B check-receipt.py EXPECTED_RECEIPT_SHA256 INDEPENDENT_IDENTITY_SHA256 < receipt.json

Do not derive expected identity from an untrusted receipt. Identity digest canonicalization is sorted-key compact JSON UTF-8 as implemented in canonical(). Checker never opens devices, does not acquire capture/identity and is not admission. Exit 1 refusal; exit 2 internally consistent receipt, NO_GO. A1 reviews before any capture or integration. Documentation patch based on pinned tracker, not applied/tested against concurrent main.
