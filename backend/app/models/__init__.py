from app.models.base import Base
from app.models.entities import (AttendanceCorrectionApproval, AttendanceCorrectionRequest, AttendanceDevice,
                                 AttendanceEvent, AttendancePolicy, AttendanceRecord, AttendanceSource, AuditLog,
                                 Branch, Department, Designation, Employee, EmployeeAddress, EmployeeCustomField,
                                 EmployeeDocument, EmployeeEmergencyContact, EmployeeEmploymentHistory,
                                 EmployeeImportJob, EmployeeLeaveBalance, Holiday, HolidayCalendar, LeaveApproval,
                                 LeaveLedgerEntry, LeavePolicy, LeavePolicyAssignment, LeaveRequest, LeaveType,
                                 Membership, Organization, OrganizationSetting, OvertimeApproval, OvertimePolicy,
                                 OvertimeRecord, Permission, RefreshToken, Role, RolePermission, Shift,
                                 ShiftAssignment, ShiftSchedule, User, UserRole, WeeklyOffPolicy, WorkforceTaskRun)
from app.models.payroll import (MinimumWageRule, PayComponent, PayrollApproval, PayrollCalendar, PayrollCompany,
                                PayrollCorrection, PayrollItem, PayrollLoan, PayrollLoanLedger, PayrollPeriod,
                                PayrollRun, Reimbursement, SalaryAssignment, SalaryAssignmentLine, PayStructure,
                                PayStructureLine, StatutoryRule, TaxConfiguration, TaxSlab, PayrollVariable)
from app.models.payroll import EmployeeTaxAdjustment
