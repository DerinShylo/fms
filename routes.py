from flask import Blueprint, render_template, redirect, url_for, request, flash, send_file, abort
from flask_login import login_user, logout_user, login_required, current_user
from io import BytesIO
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from models import User, Student, FeeRecord, Transaction, FeePolicy, create_default_users
from utils import (
    apply_fee_policy, record_payment, carry_over_overpayment,
    is_eligible_for_next_year, close_student_account
)
from __init__ import db

routes = Blueprint('routes', __name__)


# ------------------ DEFAULT USERS ------------------ #
@routes.before_app_request
def ensure_default_users():
    """Ensure default users exist on app start."""
    create_default_users()


# ------------------ AUTH ------------------ #
@routes.route('/', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return _redirect_by_role(current_user.role)

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()

        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user)
            return _redirect_by_role(user.role)
        else:
            flash("Invalid username or password", "error")

    return render_template('login.html')


@routes.route('/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    flash("Logged out successfully", "success")
    return redirect(url_for('routes.login'))


def _redirect_by_role(role: str):
    """Redirect based on role."""
    if role == "superuser":
        return redirect(url_for('routes.approve_transactions'))
    elif role == "accountant":
        return redirect(url_for('routes.dashboard'))
    else:
        flash("Unknown role assigned. Contact admin.", "error")
        logout_user()
        return redirect(url_for('routes.login'))


# ------------------ DASHBOARD ------------------ #
@routes.route('/dashboard')
@login_required
def dashboard():
    if current_user.role != "accountant":
        abort(403)
    return render_template('dashboard.html')


# ------------------ STUDENTS ------------------ #
@routes.route('/students/add', methods=['GET', 'POST'])
@login_required
def add_student():
    if current_user.role != "accountant":
        abort(403)

    if request.method == 'POST':
        new_student = Student(
            student_id=request.form['student_id'].strip(),
            student_name=request.form['student_name'].strip(),
            batch=request.form['batch'].strip(),
            department=request.form['department'].strip(),
            hostel_status=request.form['hostel_status'].strip(),
            admission_type=request.form['admission_type'].strip(),
            quota=request.form['quota'].strip(),
            scholarship=request.form.get('scholarship', '').strip() or None,
            course_duration=int(request.form['course_duration'])
        )
        db.session.add(new_student)
        db.session.commit()
        flash("Student added successfully!", "success")
        return redirect(url_for('routes.view_students'))

    return render_template('add_student.html')


@routes.route('/students')
@login_required
def view_students():
    if current_user.role != "accountant":
        abort(403)

    # Filters
    batch = request.args.get('batch')
    department = request.args.get('department')
    residence_type = request.args.get('residence_type')

    query = Student.query
    if batch:
        query = query.filter_by(batch=batch)
    if department:
        query = query.filter_by(department=department)
    if residence_type:
        query = query.filter_by(residence_type=residence_type)

    students = query.all()

    # Dropdown options
    batches = [b[0] for b in db.session.query(Student.batch).distinct()]
    departments = [d[0] for d in db.session.query(Student.department).distinct()]

    return render_template(
        'view_students.html',
        students=students,
        batches=batches,
        departments=departments
    )


# ------------------ FEES ------------------ #

# 1. Fee Info (list + filters)
@routes.route('/fee_info')
@login_required
def fee_info():
    if current_user.role != "accountant":
        abort(403)

    # Filters
    year = request.args.get('academic_year')
    batch = request.args.get('batch')
    department = request.args.get('department')

    query = Student.query
    if batch:
        query = query.filter_by(batch=batch)
    if department:
        query = query.filter_by(department=department)

    students = query.all()

    return render_template(
        'fee_info.html',
        students=students,
        selected_year=year,
        selected_batch=batch,
        selected_department=department
    )


# 2. Student Fee Details
@routes.route('/fee_info/<int:student_id>', methods=['GET', 'POST'])
@login_required
def student_fee_details(student_id):
    if current_user.role != "accountant":
        abort(403)

    student = Student.query.get_or_404(student_id)

    # Get or create record for selected year
    year = request.args.get("year", 1, type=int)  # defaults to 1st year
    record = FeeRecord.query.filter_by(student_id=student.id, academic_year=year).first()
    if not record:
        record = apply_fee_policy(student.id, year)

    # Transactions for that year
    transactions = Transaction.query.filter_by(fee_record_id=record.id).order_by(Transaction.payment_date).all()

    return render_template(
        'student_fee_details.html',
        student=student,
        record=record,
        transactions=transactions,
        year=year
    )


# 3. New Fee Entry
@routes.route('/fee_entry/<int:student_id>/<int:year>', methods=['GET', 'POST'])
@login_required
def fee_entry(student_id, year):
    if current_user.role != "accountant":
        abort(403)

    student = Student.query.get_or_404(student_id)
    record = FeeRecord.query.filter_by(student_id=student.id, academic_year=year).first()

    if not record:
        record = apply_fee_policy(student.id, year)

    # Fee types for dropdown
    fee_types = ["tuition_fee", "hostel_fee", "transport_fee", "exam_fee", "miscellaneous"]

    if request.method == 'POST':
        amount = float(request.form['amount'])
        fee_type = request.form['fee_type']
        remarks = request.form.get('remarks', '')
        receipt_no = request.form['receipt_no']
        payment_date = request.form['date']

        # Save transaction
        transaction = record_payment(record.id, amount, fee_type, remarks)
        transaction.receipt_no = receipt_no
        transaction.payment_date = payment_date
        db.session.add(transaction)
        db.session.commit()

        action = request.form.get("action")

        if action == "save":
            flash("Payment recorded successfully!", "success")
            return redirect(url_for('routes.student_fee_details', student_id=student.id, year=year))

        elif action == "print":
            flash("Payment recorded and printing receipt...", "success")
            return redirect(url_for('routes.download_receipt', transaction_id=transaction.id))

        else:  # cancel handled in template
            return redirect(url_for('routes.student_fee_details', student_id=student.id, year=year))

    return render_template(
        'fee_entry.html',
        student=student,
        record=record,
        year=year,
        fee_types=fee_types
    )

# 4. Fee History
@routes.route('/fees/history/<int:record_id>')
@login_required
def fee_history(record_id):
    if current_user.role != "accountant":
        abort(403)

    record = FeeRecord.query.get_or_404(record_id)
    transactions = Transaction.query.filter_by(fee_record_id=record.id).all()
    return render_template('fee_history.html', record=record, transactions=transactions)


# ------------------ RECEIPT PDF ------------------ #
@routes.route('/receipt/<int:transaction_id>')
@login_required
def download_receipt(transaction_id):
    if current_user.role != "accountant":
        abort(403)

    transaction = Transaction.query.get_or_404(transaction_id)
    student = transaction.fee_record.student

    buffer = BytesIO()
    p = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter

    p.setFont("Helvetica-Bold", 16)
    p.drawCentredString(width / 2.0, height - 50, "Payment Receipt")

    p.setFont("Helvetica", 12)
    p.drawString(50, height - 100, f"Student ID: {student.student_id}")
    p.drawString(50, height - 120, f"Name: {student.student_name}")
    p.drawString(50, height - 140, f"Batch: {student.batch}")
    p.drawString(50, height - 160, f"Academic Year: {transaction.fee_record.academic_year}")

    p.drawString(50, height - 200, f"Transaction ID: {transaction.id}")
    p.drawString(50, height - 220, f"Amount Paid: {transaction.amount}")
    p.drawString(50, height - 240, f"Fee Type: {transaction.payment_method}")  # adjust naming if needed
    p.drawString(50, height - 260, f"Remarks: {transaction.remarks}")
    p.drawString(50, height - 280, f"Date: {transaction.payment_date.strftime('%Y-%m-%d')}")

    p.drawString(50, 50, "This is a computer-generated receipt and does not require a signature.")

    p.showPage()
    p.save()
    buffer.seek(0)

    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"receipt_{transaction.id}.pdf",
        mimetype="application/pdf"
    )


# ------------------ FEE POLICY ------------------ #
@routes.route('/policy', methods=['GET', 'POST'])
@login_required
def fee_policy():
    if current_user.role != "accountant":
        abort(403)

    if request.method == 'POST':
        policy = FeePolicy(
            batch=request.form['batch'].strip(),
            academic_year=int(request.form['academic_year']),
            tuition_fee=float(request.form['tuition_fee']),
            hostel_fee=float(request.form['hostel_fee']),
            transport_fee=float(request.form['transport_fee'])
        )
        db.session.add(policy)
        db.session.commit()
        flash("Fee policy saved successfully!", "success")

    policies = FeePolicy.query.all()
    return render_template('fee_policy.html', policies=policies)


@routes.route('/policy/edit/<int:policy_id>', methods=['GET', 'POST'])
@login_required
def edit_fee_policy(policy_id):
    if current_user.role != "accountant":
        abort(403)

    policy = FeePolicy.query.get_or_404(policy_id)
    if request.method == 'POST':
        policy.batch = request.form['batch'].strip()
        policy.academic_year = int(request.form['academic_year'])
        policy.tuition_fee = float(request.form['tuition_fee'])
        policy.hostel_fee = float(request.form['hostel_fee'])
        policy.transport_fee = float(request.form['transport_fee'])
        db.session.commit()
        flash("Fee policy updated successfully!", "success")
        return redirect(url_for('routes.fee_policy'))

    return render_template('edit_fee_policy.html', policy=policy)


# ------------------ DUES ------------------ #
@routes.route('/dues')
@login_required
def due_list():
    if current_user.role != "accountant":
        abort(403)

    batch = request.args.get('batch')
    department = request.args.get('department')
    dues = []

    if batch and department:
        dues = FeeRecord.query.join(Student).filter(
            Student.batch == batch,
            Student.department == department,
            FeeRecord.due_amount > 0
        ).all()

    return render_template('due_list.html', dues=dues)


# ------------------ APPROVE TRANSACTIONS ------------------ #
@routes.route('/approve_transactions')
@login_required
def approve_transactions():
    if current_user.role != "superuser":
        abort(403)
    return render_template('approve_transactions.html')
