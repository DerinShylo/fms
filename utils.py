# utils.py
from datetime import datetime
from __init__ import db
from models import FeeRecord, Transaction, Student, FeePolicy


def apply_fee_policy(student_id, academic_year):
    """
    Sets up a fee record for a student using the standard fee policy.
    If no policy exists for the batch/year, raises an error.
    """
    student = Student.query.get(student_id)
    if not student:
        raise ValueError("Student not found")

    # Cast batch to int for math safety
    try:
        batch_int = int(student.batch)
    except ValueError:
        raise ValueError(f"Invalid batch value for student {student.student_id}: {student.batch}")

    policy = FeePolicy.query.filter_by(batch=student.batch, academic_year=academic_year).first()
    if not policy:
        raise ValueError("No fee policy found for this batch/year")

    total_fee = policy.tuition_fee + policy.hostel_fee + policy.transport_fee
    new_record = FeeRecord(
        student_id=student_id,
        academic_year=academic_year,
        total_fee=total_fee,
        due_amount=total_fee,
        amount_paid=0.0,
        overpayment=0.0
    )
    db.session.add(new_record)
    db.session.commit()
    return new_record


def record_payment(fee_record_id, amount, payment_method=None, remarks=None):
    """
    Records a payment for a given fee record.
    Automatically updates due_amount, handles overpayment carry-over,
    and returns the Transaction object.
    """
    fee_record = FeeRecord.query.get(fee_record_id)
    if not fee_record:
        raise ValueError("Fee record not found")

    # Record transaction — must match Transaction.payment_date in models.py
    transaction = Transaction(
        fee_record_id=fee_record_id,
        amount=amount,
        payment_method=payment_method or "Cash",
        remarks=remarks or "",
        payment_date=datetime.now()
    )
    db.session.add(transaction)

    # Update amounts
    fee_record.amount_paid += amount
    fee_record.due_amount = fee_record.total_fee - fee_record.amount_paid

    if fee_record.due_amount < 0:
        fee_record.overpayment = abs(fee_record.due_amount)
        fee_record.due_amount = 0.0
        # Carry over to next year if exists
        carry_over_overpayment(fee_record.student_id, fee_record.academic_year)
    else:
        fee_record.overpayment = 0.0

    db.session.commit()
    return transaction


def carry_over_overpayment(student_id, prev_year):
    """
    Moves any overpayment from the previous year into the next year's fee record.
    If the next year's record doesn't exist, creates it using fee policy.
    """
    prev_record = FeeRecord.query.filter_by(student_id=student_id, academic_year=prev_year).first()
    if not prev_record or prev_record.overpayment <= 0:
        return None  # Nothing to carry forward

    # Ensure batch math works even if stored as string
    student = Student.query.get(student_id)
    try:
        batch_int = int(student.batch)
    except ValueError:
        return None

    next_year = prev_year + 1
    if not student or (next_year - batch_int) >= student.course_duration:
        return None  # No more years in course

    next_record = FeeRecord.query.filter_by(student_id=student_id, academic_year=next_year).first()
    if not next_record:
        # Auto-create using fee policy
        next_record = apply_fee_policy(student_id, next_year)

    # Deduct overpayment from next year's due
    next_record.amount_paid += prev_record.overpayment
    next_record.due_amount = max(0.0, next_record.total_fee - next_record.amount_paid)

    if next_record.due_amount == 0 and next_record.amount_paid > next_record.total_fee:
        next_record.overpayment = next_record.amount_paid - next_record.total_fee
    else:
        next_record.overpayment = 0.0

    # Clear overpayment from previous record
    prev_record.overpayment = 0.0

    db.session.commit()
    return next_record


def is_eligible_for_next_year(student_id, current_year):
    """
    Checks if the student has cleared dues for the current academic year
    and is still within course duration.
    """
    student = Student.query.get(student_id)
    if not student:
        return False

    try:
        batch_int = int(student.batch)
    except ValueError:
        return False

    current_record = FeeRecord.query.filter_by(student_id=student_id, academic_year=current_year).first()
    if not current_record or current_record.due_amount > 0:
        return False

    years_completed = current_year - batch_int + 1
    return years_completed < student.course_duration


def close_student_account(student_id):
    """
    Marks a student's account as closed after the final academic year.
    """
    student = Student.query.get(student_id)
    if not student:
        raise ValueError("Student not found")

    all_records = FeeRecord.query.filter_by(student_id=student_id).all()
    if all(r.due_amount == 0 for r in all_records) and len(all_records) >= student.course_duration:
        student.account_closed = True
        db.session.commit()
        return True
    return False
