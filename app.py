import os
import sqlite3
from datetime import date, datetime
from functools import wraps
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, send_file
from dateutil.relativedelta import relativedelta

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'revenue_commission_secret_key_1995_#_secure')
PIN_CODE = os.environ.get('APP_PIN', '1995')

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'revenue.db')


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db():
    conn = get_db()
    with conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_info TEXT NOT NULL,
                order_date TEXT NOT NULL,
                discount REAL NOT NULL DEFAULT 0,
                discount_input TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                item_name TEXT NOT NULL,
                price REAL NOT NULL DEFAULT 0,
                quantity INTEGER NOT NULL DEFAULT 1,
                discount REAL NOT NULL DEFAULT 0,
                discount_input TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
            );
        """)
        # Migrate existing tables if discount columns are missing
        order_cols = {row['name'] for row in conn.execute("PRAGMA table_info(orders)").fetchall()}
        if 'discount' not in order_cols:
            conn.execute("ALTER TABLE orders ADD COLUMN discount REAL NOT NULL DEFAULT 0;")
        if 'discount_input' not in order_cols:
            conn.execute("ALTER TABLE orders ADD COLUMN discount_input TEXT NOT NULL DEFAULT '';")

        item_cols = {row['name'] for row in conn.execute("PRAGMA table_info(order_items)").fetchall()}
        if 'discount' not in item_cols:
            conn.execute("ALTER TABLE order_items ADD COLUMN discount REAL NOT NULL DEFAULT 0;")
        if 'discount_input' not in item_cols:
            conn.execute("ALTER TABLE order_items ADD COLUMN discount_input TEXT NOT NULL DEFAULT '';")

        # Indexing for fast period query
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_date ON orders(order_date);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_items_order_id ON order_items(order_id);")
    conn.close()


init_db()


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in'):
            if request.path.startswith('/api/'):
                return jsonify({'success': False, 'message': 'Chưa đăng nhập'}), 401
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


# ------------------ LOGIC CHU KỲ CHỐT SỔ (TỪ NGÀY 9 ĐẾN NGÀY 8) ------------------
def get_cycle_dates(closing_year: int, closing_month: int):
    """
    Kỳ chốt tháng M/Năm Y:
    Kết thúc: 23:59 ngày 08/M/Y
    Bắt đầu: 00:00 ngày 09 của tháng liền trước (M-1)
    """
    end_date = date(closing_year, closing_month, 8)
    start_date = (end_date - relativedelta(months=1)).replace(day=9)
    return start_date, end_date


def get_current_cycle():
    """
    Tự động xác định chu kỳ hiện tại theo ngày hôm nay.
    Nếu ngày hôm nay > 8: Đang thuộc kỳ chốt ngày 08 tháng sau.
    Nếu ngày hôm nay <= 8: Đang thuộc kỳ chốt ngày 08 tháng này.
    """
    today = date.today()
    if today.day > 8:
        closing_dt = today + relativedelta(months=1)
    else:
        closing_dt = today
    return closing_dt.year, closing_dt.month


def get_cycle_metadata(closing_year: int, closing_month: int):
    start_date, end_date = get_cycle_dates(closing_year, closing_month)
    closing_dt = date(closing_year, closing_month, 8)
    prev_dt = closing_dt - relativedelta(months=1)
    next_dt = closing_dt + relativedelta(months=1)

    return {
        'closing_year': closing_year,
        'closing_month': closing_month,
        'start_date': start_date.strftime('%Y-%m-%d'),
        'end_date': end_date.strftime('%Y-%m-%d'),
        'start_display': start_date.strftime('%d/%m/%Y'),
        'end_display': end_date.strftime('%d/%m/%Y'),
        'cycle_label': f"Kỳ chốt 08/{closing_month:02d}/{closing_year}",
        'cycle_detail': f"Từ 09/{start_date.month:02d}/{start_date.year} đến 08/{closing_month:02d}/{closing_year}",
        'prev_cycle': {'year': prev_dt.year, 'month': prev_dt.month},
        'next_cycle': {'year': next_dt.year, 'month': next_dt.month}
    }


# ------------------ ROUTES ------------------
@app.route('/login', methods=['GET', 'POST'])
def login():
    if session.get('logged_in'):
        return redirect(url_for('index'))

    if request.method == 'POST':
        pin = request.form.get('pin', '').strip()
        if pin == PIN_CODE:
            session['logged_in'] = True
            return redirect(url_for('index'))
        else:
            return render_template('login.html', error="Mã PIN không chính xác, vui lòng thử lại!")

    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.route('/backup-db')
@login_required
def backup_db():
    if not os.path.exists(DB_PATH):
        return jsonify({'success': False, 'message': 'Chưa có file cơ sở dữ liệu'}), 404
    filename = f"revenue_backup_{date.today().strftime('%Y%m%d')}.db"
    return send_file(DB_PATH, as_attachment=True, download_name=filename)


@app.route('/')
@login_required
def index():
    cur_year, cur_month = get_current_cycle()
    year = request.args.get('year', default=cur_year, type=int)
    month = request.args.get('month', default=cur_month, type=int)
    
    # Boundary check for valid month
    if month < 1 or month > 12:
        year, month = cur_year, cur_month

    cycle_info = get_cycle_metadata(year, month)
    today_str = date.today().strftime('%Y-%m-%d')
    return render_template('index.html', cycle=cycle_info, today=today_str)


# ------------------ API ENDPOINTS ------------------
@app.route('/api/cycle-orders', methods=['GET'])
@login_required
def api_get_cycle_orders():
    cur_year, cur_month = get_current_cycle()
    year = request.args.get('year', default=cur_year, type=int)
    month = request.args.get('month', default=cur_month, type=int)

    cycle_info = get_cycle_metadata(year, month)
    start_date = cycle_info['start_date']
    end_date = cycle_info['end_date']

    conn = get_db()
    
    # Query orders within cycle dates
    orders_rows = conn.execute("""
        SELECT id, customer_info, order_date, discount, discount_input, created_at
        FROM orders
        WHERE order_date >= ? AND order_date <= ?
        ORDER BY order_date DESC, id DESC;
    """, (start_date, end_date)).fetchall()

    orders_list = []
    total_cycle_revenue = 0.0
    total_cycle_discount = 0.0

    for order_row in orders_rows:
        order_id = order_row['id']
        items_rows = conn.execute("""
            SELECT id, item_name, price, quantity, discount, discount_input
            FROM order_items
            WHERE order_id = ?
            ORDER BY id ASC;
        """, (order_id,)).fetchall()

        items = []
        items_total = 0.0
        order_item_discounts = 0.0
        for item in items_rows:
            p = float(item['price'])
            q = int(item['quantity'])
            raw_subtotal = p * q
            d_input = (item['discount_input'] or '').strip()
            if d_input.endswith('%'):
                d, _ = _resolve_discount(d_input, raw_subtotal)
            else:
                d = max(0.0, float(item['discount'] or 0))
            subtotal = max(0.0, raw_subtotal - d)
            item_comm = round(subtotal * 0.04, 2)
            items_total += subtotal
            order_item_discounts += d
            items.append({
                'id': item['id'],
                'item_name': item['item_name'],
                'price': p,
                'quantity': q,
                'discount': d,
                'discount_input': d_input or (str(int(d)) if d > 0 else ''),
                'raw_subtotal': raw_subtotal,
                'subtotal': subtotal,
                'commission': item_comm
            })

        order_d_input = (order_row['discount_input'] or '').strip()
        if order_d_input.endswith('%'):
            order_discount, _ = _resolve_discount(order_d_input, items_total)
        else:
            order_discount = max(0.0, float(order_row['discount'] or 0))
        order_total = max(0.0, items_total - order_discount)
        order_commission = round(order_total * 0.04, 2)
        total_cycle_revenue += order_total
        total_cycle_discount += (order_discount + order_item_discounts)

        # Format display date (dd/mm/yyyy)
        try:
            d_obj = datetime.strptime(order_row['order_date'], '%Y-%m-%d')
            date_display = d_obj.strftime('%d/%m/%Y')
        except Exception:
            date_display = order_row['order_date']

        orders_list.append({
            'id': order_id,
            'customer_info': order_row['customer_info'],
            'order_date': order_row['order_date'],
            'date_display': date_display,
            'created_at': order_row['created_at'],
            'items': items,
            'items_count': len(items),
            'items_total': items_total,
            'discount': order_discount,
            'discount_input': order_d_input or (str(int(order_discount)) if order_discount > 0 else ''),
            'total_amount': order_total,
            'commission_4pct': order_commission
        })

    conn.close()

    total_cycle_commission = round(total_cycle_revenue * 0.04, 2)

    return jsonify({
        'success': True,
        'cycle': cycle_info,
        'summary': {
            'total_orders': len(orders_list),
            'total_revenue': total_cycle_revenue,
            'total_commission': total_cycle_commission,
            'total_discount': total_cycle_discount,
            'commission_rate': 0.04
        },
        'orders': orders_list
    })


@app.route('/api/orders/<int:order_id>', methods=['GET'])
@login_required
def api_get_order(order_id):
    conn = get_db()
    order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if not order:
        conn.close()
        return jsonify({'success': False, 'message': 'Không tìm thấy hóa đơn'}), 404

    items = conn.execute("SELECT * FROM order_items WHERE order_id = ? ORDER BY id ASC", (order_id,)).fetchall()
    conn.close()

    order_d = max(0.0, float(order['discount'] or 0))
    order_d_input = (order['discount_input'] or '').strip() or (str(int(order_d)) if order_d > 0 else '')

    return jsonify({
        'success': True,
        'order': {
            'id': order['id'],
            'customer_info': order['customer_info'],
            'order_date': order['order_date'],
            'discount': order_d,
            'discount_input': order_d_input,
            'items': [{
                'id': it['id'],
                'item_name': it['item_name'],
                'price': float(it['price']),
                'quantity': int(it['quantity']),
                'discount': max(0.0, float(it['discount'] or 0)),
                'discount_input': (it['discount_input'] or '').strip() or (
                    str(int(float(it['discount']))) if float(it['discount'] or 0) > 0 else ''
                )
            } for it in items]
        }
    })


def _resolve_discount(raw_val, base_amount):
    """
    Parse a discount expression:
    - '10%' or '10.5%' -> percent of base_amount
    - '10000' or '10.000' or 10000 -> direct VNĐ amount
    Returns (resolved_vnd_amount, normalized_input_str).
    Raises ValueError if invalid or negative.
    """
    if raw_val is None or raw_val == '':
        return 0.0, ''

    if isinstance(raw_val, (int, float)):
        amt = float(raw_val)
        if amt < 0:
            raise ValueError('negative')
        amt = round(amt)
        return amt, (str(int(amt)) if amt > 0 else '')

    s = str(raw_val).strip()
    if not s:
        return 0.0, ''

    if s.endswith('%'):
        num_str = s[:-1].strip().replace(',', '.')
        pct = float(num_str)
        if pct < 0 or pct > 100:
            raise ValueError('percent_range')
        amt = round(base_amount * pct / 100.0)
        norm = f"{pct:g}%" if pct > 0 else ''
        return amt, norm

    # Direct VNĐ amount (strip optional currency suffix and thousand separators)
    cleaned = s.lower().replace('đ', '').replace('d', '').replace('.', '').replace(',', '').replace(' ', '')
    if not cleaned:
        return 0.0, ''
    amt = float(cleaned)
    if amt < 0:
        raise ValueError('negative')
    amt = round(amt)
    return amt, (str(int(amt)) if amt > 0 else '')


def _parse_order_payload(data, date_error_msg):
    """Validate and normalize order creation/update payload."""
    customer_info = (data.get('customer_info') or '').strip()
    order_date = (data.get('order_date') or '').strip()
    items = data.get('items', [])

    if not customer_info:
        return None, (jsonify({'success': False, 'message': 'Vui lòng nhập Biển số xe hoặc Tên khách'}), 400)
    if not order_date:
        return None, (jsonify({'success': False, 'message': date_error_msg}), 400)
    if not items or not isinstance(items, list) or len(items) == 0:
        return None, (jsonify({'success': False, 'message': 'Hóa đơn phải có ít nhất 1 món hàng'}), 400)

    valid_items = []
    items_total = 0.0
    for idx, item in enumerate(items):
        item_name = (item.get('item_name') or '').strip()
        if not item_name:
            return None, (jsonify({'success': False, 'message': f'Dòng {idx+1}: Tên món không được để trống'}), 400)
        try:
            price = float(item.get('price', 0))
            if price < 0:
                raise ValueError()
        except (ValueError, TypeError):
            return None, (jsonify({'success': False, 'message': f'Dòng {idx+1}: Đơn giá không hợp lệ'}), 400)

        try:
            quantity = int(item.get('quantity', 1))
            if quantity < 1:
                quantity = 1
        except (ValueError, TypeError):
            quantity = 1

        raw_item_disc = item.get('discount_input') if item.get('discount_input') not in (None, '') else item.get('discount', 0)
        try:
            item_discount, item_discount_input = _resolve_discount(raw_item_disc, price * quantity)
        except ValueError:
            return None, (jsonify({'success': False, 'message': f'Dòng {idx+1}: Giảm giá món không hợp lệ (VD: 10% hoặc 10000)'}), 400)

        items_total += max(0.0, price * quantity - item_discount)
        valid_items.append((item_name, price, quantity, item_discount, item_discount_input))

    raw_order_disc = data.get('discount_input') if data.get('discount_input') not in (None, '') else data.get('discount', 0)
    try:
        order_discount, order_discount_input = _resolve_discount(raw_order_disc, items_total)
    except ValueError:
        return None, (jsonify({'success': False, 'message': 'Giảm giá hóa đơn không hợp lệ (VD: 10% hoặc 10000)'}), 400)

    return {
        'customer_info': customer_info,
        'order_date': order_date,
        'discount': order_discount,
        'discount_input': order_discount_input,
        'items': valid_items
    }, None


@app.route('/api/orders', methods=['POST'])
@login_required
def api_create_order():
    data = request.get_json() or {}
    parsed, err = _parse_order_payload(data, 'Vui lòng chọn ngày tạo đơn')
    if err:
        return err

    conn = get_db()
    with conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO orders (customer_info, order_date, discount, discount_input)
            VALUES (?, ?, ?, ?)
        """, (parsed['customer_info'], parsed['order_date'], parsed['discount'], parsed['discount_input']))
        order_id = cursor.lastrowid

        for item_name, price, quantity, item_discount, item_discount_input in parsed['items']:
            cursor.execute("""
                INSERT INTO order_items (order_id, item_name, price, quantity, discount, discount_input)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (order_id, item_name, price, quantity, item_discount, item_discount_input))

    conn.close()
    return jsonify({'success': True, 'message': 'Tạo đơn hàng thành công!', 'order_id': order_id})


@app.route('/api/orders/<int:order_id>', methods=['PUT'])
@login_required
def api_update_order(order_id):
    data = request.get_json() or {}
    parsed, err = _parse_order_payload(data, 'Vui lòng chọn ngày hóa đơn')
    if err:
        return err

    conn = get_db()
    with conn:
        cursor = conn.cursor()
        # Check order existence
        exist = cursor.execute("SELECT id FROM orders WHERE id = ?", (order_id,)).fetchone()
        if not exist:
            conn.close()
            return jsonify({'success': False, 'message': 'Không tìm thấy hóa đơn'}), 404

        # Update order header
        cursor.execute("""
            UPDATE orders
            SET customer_info = ?, order_date = ?, discount = ?, discount_input = ?
            WHERE id = ?
        """, (parsed['customer_info'], parsed['order_date'], parsed['discount'], parsed['discount_input'], order_id))

        # Clear existing items and re-insert
        cursor.execute("DELETE FROM order_items WHERE order_id = ?", (order_id,))
        for item_name, price, quantity, item_discount, item_discount_input in parsed['items']:
            cursor.execute("""
                INSERT INTO order_items (order_id, item_name, price, quantity, discount, discount_input)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (order_id, item_name, price, quantity, item_discount, item_discount_input))

    conn.close()
    return jsonify({'success': True, 'message': 'Cập nhật đơn hàng thành công!'})


@app.route('/api/orders/<int:order_id>', methods=['DELETE'])
@login_required
def api_delete_order(order_id):
    conn = get_db()
    with conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM orders WHERE id = ?", (order_id,))
        if cursor.rowcount == 0:
            conn.close()
            return jsonify({'success': False, 'message': 'Không tìm thấy đơn hàng cần xóa'}), 404
    conn.close()
    return jsonify({'success': True, 'message': 'Đã xóa đơn hàng thành công!'})


if __name__ == '__main__':
    # Local development server
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=True)
