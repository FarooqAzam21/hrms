# Payroll accounting integration boundary

Payroll finalization stores an immutable gross-to-net snapshot. It does not post a journal because this repository has no chart of accounts, journal, posting-period, or accounting-ledger subsystem. PayrollRun accounting status and accounting reference reserve the integration status boundary; they are not evidence that a journal was posted.

When an accounting subsystem is added, it should consume only finalized payroll snapshots and create a journal under one idempotency key per payroll run and revision. Posting and a payroll status transition should be coordinated in one database transaction where both systems share a database. Otherwise use a transactional outbox and an idempotent consumer. A correction should create a reversing journal and a separately balanced adjustment journal; it must never mutate the original payroll snapshot.

Recommended mapping (amounts must come from the stored payroll snapshot):

| Debit | Credit |
| --- | --- |
| Salary expense: gross earnings less non-payable unpaid leave and absence reductions | Income tax payable: employee withholding |
| Reimbursement expense: approved reimbursements | EOBI payable: applicable employer and employee portions, separated by the local chart mapping |
| Employer contribution expense: employer statutory liabilities and employer-only components | Provincial social security payable: applicable provincial contribution portions |
|  | Other employee deductions payable: component and loan recovery deductions; unpaid-leave and absence reductions are contra salary expense, not liabilities |
|  | Net salary payable: net salary after tax, statutory deductions, other deductions, and reimbursements |
|  | Bank payment clearing: only on an approved bank payment/export operation; clear net salary payable in a separate balanced payment journal |

The accounting integration must classify reimbursements and statutory employee/employer shares according to organization-approved accounts. The table gives account categories, not a legal or accounting policy determination. Each journal must satisfy total debits = total credits and persist source run, revision, currency, posting date, actor, and idempotency key.
