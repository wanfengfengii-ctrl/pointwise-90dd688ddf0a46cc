"""Run this project's full unittest suite and the join-recovery verification.

The unittest discovery covers the original workshop regression plus the new
recovery scenarios (tests/test_recovery.py).  The recovery lab's assertive
`verify` stage is then run in-process as the standalone business checker
documented in RECOVERY.md; any failure makes this entry exit non-zero.
"""
import sys
import unittest


def run_recovery_verification():
    import recovery_lab

    result = recovery_lab.verify()
    cold = result['cold_read']
    lost = result['lost_reply']
    first = result['first_signing']
    legacy = result['legacy']
    print(
        'RECOVERY VERIFY PASS '
        f"cold_readers={cold['single_bench_readers']} "
        f"lost_reply={lost['lost_reply']} "
        f"first_outage_statuses=({first['not_found']},{first['insufficient_evidence']}) "
        f"first_width={first['piece']['width']} "
        f"legacy_width={legacy['legacy_width']}",
    )


def main():
    suite = unittest.defaultTestLoader.discover('tests', top_level_dir='.')
    if suite.countTestCases():
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    else:
        print('No tests discovered in tests/', file=sys.stderr)
        result = unittest.TestResult()
    for status, failed_cases in (
        ('FAIL', (test for test, _ in result.failures)),
        ('ERROR', (test for test, _ in result.errors)),
        ('UNEXPECTED_SUCCESS', result.unexpectedSuccesses),
    ):
        for test in failed_cases:
            print(f'{status} {test.id()}')
    successful = result.testsRun > 0 and result.wasSuccessful()
    print(f'TEST SUMMARY total={result.testsRun} failures={len(result.failures)} '
          f'errors={len(result.errors)} skipped={len(result.skipped)} '
          f'expected_failures={len(result.expectedFailures)} '
          f'unexpected_successes={len(result.unexpectedSuccesses)} '
          f'result={"PASS" if successful else "FAIL"}')
    if not successful:
        return 1
    try:
        run_recovery_verification()
    except Exception as error:  # noqa: BLE001 - report any recovery assertion failure
        print(f'RECOVERY VERIFY FAIL {type(error).__name__}: {error}', file=sys.stderr)
        return 1
    print('RECOVERY SUMMARY scenarios=4 result=PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
