from flask import Flask, render_template, request, jsonify, redirect, url_for, session
import json, os
from datetime import datetime

app = Flask(__name__)
app.secret_key = 'consorcio_v1_2024'
DATA_FILE = 'data.json'

# ── persistence ───────────────────────────────────────────────────────────────
def load():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {'edificios': [], 'unidades': [], 'gastos': [], 'cobranzas': []}

def save(data):
    with open(DATA_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def ensure_edificios(data):
    if 'edificios' not in data:
        data['edificios'] = []
    return data

def recalc_coef_by_edificio(unidades, edificios):
    """Recalculate coefficients per building. If unit has edificio_id, use that building's m2_total. Otherwise fall back to global."""
    edificio_map = {e['id']: e for e in edificios}
    
    # Group units by edificio
    grupos = {}
    sin_edificio = []
    for u in unidades:
        eid = u.get('edificio_id')
        if eid and eid in edificio_map:
            grupos.setdefault(eid, []).append(u)
        else:
            sin_edificio.append(u)
    
    # Calc coef per building group
    for eid, units in grupos.items():
        edificio = edificio_map[eid]
        total_m2_edif = float(edificio.get('m2_totales', 0) or 0)
        # If building has m2_totales set, use it; otherwise sum from units
        if total_m2_edif <= 0:
            total_m2_edif = sum(float(u.get('m2_unidad', 0) or 0) for u in units)
        for u in units:
            m2 = float(u.get('m2_unidad', 0) or 0)
            u['coeficiente'] = round(m2 / total_m2_edif, 6) if total_m2_edif > 0 else 0
    
    # Units without building - use global calc
    if sin_edificio:
        total_global = sum(float(u.get('m2_unidad', 0) or 0) for u in sin_edificio)
        for u in sin_edificio:
            m2 = float(u.get('m2_unidad', 0) or 0)
            u['coeficiente'] = round(m2 / total_global, 6) if total_global > 0 else 0
    
    total_m2_global = sum(float(u.get('m2_unidad', 0) or 0) for u in unidades)
    return unidades, total_m2_global

def recalc_coef(unidades):
    """Legacy: recalc using m2_totales_edificio from unit itself (fallback)."""
    total = sum(float(u.get('m2_unidad', 0) or 0) for u in unidades)
    for u in unidades:
        m2 = float(u.get('m2_unidad', 0) or 0)
        u['coeficiente'] = round(m2 / total, 6) if total > 0 else 0
    return unidades, total

def fmt_ars(val):
    try:
        return '$ {:,.0f}'.format(float(val)).replace(',', '.')
    except:
        return '$ 0'

def calcular_saldo_pendiente(unidad, gastos_mes):
    """Calculate what a unit owes based on its coefficient and the month's expenses."""
    coef = float(unidad.get('coeficiente', 0))
    total = sum(float(g.get('monto', 0)) for g in gastos_mes)
    return round(total * coef, 2)

@app.context_processor
def ctx():
    now = datetime.now()
    return {'now_str': now.strftime('%d/%m/%Y %H:%M'),
            'today': now.strftime('%Y-%m-%d'),
            'mes_actual': now.strftime('%B %Y').capitalize(),
            'fmt_ars': fmt_ars}

# ── auth ──────────────────────────────────────────────────────────────────────
@app.route('/')
def index():
    return redirect(url_for('tablero') if session.get('logged_in') else url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    err = None
    if request.method == 'POST':
        u, p = request.form.get('username',''), request.form.get('password','')
        if u == 'admin@consorcio.com' and p == 'admin123':
            session['logged_in'] = True
            session['user'] = 'Admin Central'
            return redirect(url_for('tablero'))
        err = 'Credenciales incorrectas.'
    return render_template('login.html', err=err)

@app.route('/logout')
def logout():
    session.clear(); return redirect(url_for('login'))

def auth():
    return session.get('logged_in')

# ── tablero ───────────────────────────────────────────────────────────────────
@app.route('/tablero')
def tablero():
    if not auth(): return redirect(url_for('login'))
    data = ensure_edificios(load())
    units, total_m2 = recalc_coef_by_edificio(data.get('unidades', []), data.get('edificios', []))
    gastos = data.get('gastos', [])
    cobs   = data.get('cobranzas', [])
    mes    = datetime.now().strftime('%Y-%m')
    gastos_mes = [g for g in gastos if g.get('fecha','').startswith(mes)]
    total_gastos_mes = sum(float(g.get('monto',0)) for g in gastos_mes)
    # Recalcular saldos pendientes (igual que en /cobranzas)
    units_map = {u['id']: u for u in units}
    for cob in cobs:
        if not cob.get('pagado'):
            u_cob = units_map.get(cob.get('unidad_id'))
            if u_cob:
                coef = float(u_cob.get('coeficiente', 0))
                cob['saldo_pendiente'] = round(total_gastos_mes * coef, 2)
    pagadas   = sum(1 for c in cobs if c.get('pagado'))
    pendientes = len(units) - pagadas
    recaudado = sum(float(c.get('monto_pagado',0)) for c in cobs if c.get('pagado'))
    total_deuda = sum(float(c.get('saldo_pendiente',0)) for c in cobs if not c.get('pagado'))
    return render_template('tablero.html',
        units=units, total_m2=total_m2,
        total_gastos_mes=total_gastos_mes,
        pagadas=pagadas, pendientes=pendientes,
        recaudado=recaudado, total_deuda=total_deuda,
        gastos_recientes=gastos[-5:][::-1],
        cobs_recientes=[c for c in cobs if not c.get('pagado')][:5],
        edificios=data.get('edificios', []))

# ── edificios ──────────────────────────────────────────────────────────────────
@app.route('/edificios')
def edificios():
    if not auth(): return redirect(url_for('login'))
    data = ensure_edificios(load())
    edifs = data.get('edificios', [])
    units = data.get('unidades', [])
    # Add unit count per building
    for e in edifs:
        e['cant_unidades'] = sum(1 for u in units if u.get('edificio_id') == e['id'])
        e['m2_totales'] = float(e.get('m2_totales') or 0)
    return render_template('edificios.html', edificios=edifs)

@app.route('/api/edificios', methods=['POST'])
def api_add_edificio():
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    campos = ['nombre','direccion','localidad','m2_totales','pisos','año_construccion','notas']
    nuevo = {c: request.form.get(c,'').strip() for c in campos}
    if not nuevo['nombre']:
        return jsonify({'error':'El nombre es obligatorio'}), 400
    nuevo['id'] = datetime.now().strftime('%Y%m%d%H%M%S%f')
    nuevo['fecha_alta'] = datetime.now().strftime('%d/%m/%Y')
    data['edificios'].append(nuevo)
    save(data)
    return jsonify({'success': True, 'edificio': nuevo})

@app.route('/api/edificios/<eid>', methods=['GET'])
def api_get_edificio(eid):
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    e = next((x for x in data['edificios'] if x['id'] == eid), None)
    if not e: return jsonify({'error':'No encontrado'}), 404
    return jsonify(e)

@app.route('/api/edificios/<eid>', methods=['PUT'])
def api_edit_edificio(eid):
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    e = next((x for x in data['edificios'] if x['id'] == eid), None)
    if not e: return jsonify({'error':'No encontrado'}), 404
    campos = ['nombre','direccion','localidad','m2_totales','pisos','año_construccion','notas']
    for c in campos:
        val = request.form.get(c)
        if val is not None:
            e[c] = val.strip()
    # Recalculate coefficients for units in this building
    recalc_coef_by_edificio(data['unidades'], data['edificios'])
    save(data)
    return jsonify({'success': True})

@app.route('/api/edificios/<eid>', methods=['DELETE'])
def api_del_edificio(eid):
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    # Unlink units from this building
    for u in data['unidades']:
        if u.get('edificio_id') == eid:
            u['edificio_id'] = None
            u['edificio_nombre'] = None
    data['edificios'] = [x for x in data['edificios'] if x['id'] != eid]
    save(data)
    return jsonify({'success': True})

# ── carga datos ───────────────────────────────────────────────────────────────
@app.route('/carga-datos')
def carga_datos():
    if not auth(): return redirect(url_for('login'))
    data = ensure_edificios(load())
    units, total_m2 = recalc_coef_by_edificio(data.get('unidades', []), data.get('edificios', []))
    edificios = data.get('edificios', [])
    # Add building name to units for display
    edif_map = {e['id']: e['nombre'] for e in edificios}
    for u in units:
        u['edificio_nombre'] = edif_map.get(u.get('edificio_id'), '—')
    return render_template('carga_datos.html', units=units, total_m2=total_m2, edificios=edificios)

@app.route('/api/unidades', methods=['POST'])
def api_add_unit():
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    campos = ['propietario','unidad','categoria','estado_ocupacion',
              'm2_unidad','m2_totales_edificio','email','telefono','dni_cuit','edificio_id']
    nueva = {c: request.form.get(c,'').strip() for c in campos}
    if not nueva['propietario'] or not nueva['unidad']:
        return jsonify({'error':'Propietario y Unidad son obligatorios'}), 400
    nueva['id'] = datetime.now().strftime('%Y%m%d%H%M%S%f')
    nueva['fecha_alta'] = datetime.now().strftime('%d/%m/%Y')
    # Link to building if provided
    if nueva.get('edificio_id'):
        edif = next((e for e in data['edificios'] if e['id'] == nueva['edificio_id']), None)
        if edif:
            nueva['edificio_nombre'] = edif['nombre']
    data['unidades'].append(nueva)
    recalc_coef_by_edificio(data['unidades'], data['edificios'])
    # Calculate saldo based on current month gastos
    mes = datetime.now().strftime('%Y-%m')
    gastos_mes = [g for g in data.get('gastos', []) if g.get('fecha','').startswith(mes)]
    saldo = calcular_saldo_pendiente(nueva, gastos_mes)
    # sync cobranzas
    data['cobranzas'].append({
        'unidad_id': nueva['id'],
        'unidad': nueva['unidad'],
        'propietario': nueva['propietario'],
        'edificio_nombre': nueva.get('edificio_nombre', ''),
        'pagado': False, 'fecha_pago': None, 'monto_pagado': 0,
        'saldo_pendiente': saldo
    })
    save(data)
    return jsonify({'success': True})

@app.route('/api/unidades/<uid>', methods=['GET'])
def api_get_unit(uid):
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    u = next((x for x in data['unidades'] if x['id'] == uid), None)
    if not u: return jsonify({'error':'No encontrado'}), 404
    return jsonify(u)

@app.route('/api/unidades/<uid>', methods=['PUT'])
def api_edit_unit(uid):
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    u = next((x for x in data['unidades'] if x['id'] == uid), None)
    if not u: return jsonify({'error':'No encontrado'}), 404
    campos = ['propietario','unidad','categoria','estado_ocupacion',
              'm2_unidad','m2_totales_edificio','email','telefono','dni_cuit','edificio_id']
    for c in campos:
        val = request.form.get(c)
        if val is not None:
            u[c] = val.strip()
    # Link building name
    if u.get('edificio_id'):
        edif = next((e for e in data['edificios'] if e['id'] == u['edificio_id']), None)
        if edif:
            u['edificio_nombre'] = edif['nombre']
        else:
            u['edificio_nombre'] = ''
    else:
        u['edificio_nombre'] = ''
    recalc_coef_by_edificio(data['unidades'], data['edificios'])
    # sync cobranzas label + recalc saldo
    mes = datetime.now().strftime('%Y-%m')
    gastos_mes = [g for g in data.get('gastos', []) if g.get('fecha','').startswith(mes)]
    for cob in data['cobranzas']:
        if cob.get('unidad_id') == uid:
            cob['unidad'] = u['unidad']
            cob['propietario'] = u['propietario']
            cob['edificio_nombre'] = u.get('edificio_nombre', '')
            if not cob.get('pagado'):
                cob['saldo_pendiente'] = calcular_saldo_pendiente(u, gastos_mes)
    save(data)
    return jsonify({'success': True})

@app.route('/api/unidades/<uid>', methods=['DELETE'])
def api_del_unit(uid):
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    data['unidades']  = [x for x in data['unidades']  if x['id'] != uid]
    data['cobranzas'] = [x for x in data['cobranzas'] if x.get('unidad_id') != uid]
    recalc_coef_by_edificio(data['unidades'], data['edificios'])
    save(data)
    return jsonify({'success': True})

# ── gastos ────────────────────────────────────────────────────────────────────
@app.route('/gastos')
def gastos():
    if not auth(): return redirect(url_for('login'))
    data = ensure_edificios(load())
    units, total_m2 = recalc_coef_by_edificio(data.get('unidades', []), data.get('edificios', []))
    all_gastos = data.get('gastos', [])
    mes_filter = request.args.get('mes', datetime.now().strftime('%Y-%m'))
    gastos_mes = [g for g in all_gastos if g.get('fecha','').startswith(mes_filter)]
    total_mes  = sum(float(g.get('monto',0)) for g in gastos_mes)
    # distribution
    dist = []
    for u in units:
        coef = u.get('coeficiente', 0)
        dist.append({'unidad': u['unidad'], 'propietario': u['propietario'],
                     'm2': u.get('m2_unidad',0), 'coeficiente': coef,
                     'monto': round(total_mes * coef, 2)})
    # available months
    meses = sorted({g['fecha'][:7] for g in all_gastos if g.get('fecha')}, reverse=True)
    return render_template('gastos.html',
        gastos=gastos_mes, all_gastos=all_gastos,
        total_mes=total_mes, dist=dist,
        mes_filter=mes_filter, meses=meses,
        total_m2=total_m2)

@app.route('/api/gastos', methods=['POST'])
def api_add_gasto():
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    g = {
        'id':          datetime.now().strftime('%Y%m%d%H%M%S%f'),
        'descripcion': request.form.get('descripcion','').strip(),
        'categoria':   request.form.get('categoria','Otros'),
        'monto':       float(request.form.get('monto','0') or 0),
        'fecha':       request.form.get('fecha', datetime.now().strftime('%Y-%m-%d')),
        'tipo':        request.form.get('tipo','Ordinario'),
        'estado':      request.form.get('estado','Pendiente'),
        'notas':       request.form.get('notas','').strip(),
    }
    if not g['descripcion'] or float(g['monto'] or 0) <= 0:
        return jsonify({'error':'Descripción y monto son requeridos'}), 400
    data['gastos'].append(g)
    # Recalculate saldos for unpaid cobranzas
    mes = g['fecha'][:7]
    gastos_mes = [x for x in data['gastos'] if x.get('fecha','').startswith(mes)]
    total_mes = sum(float(x.get('monto',0)) for x in gastos_mes)
    units_map = {u['id']: u for u in data['unidades']}
    for cob in data['cobranzas']:
        if not cob.get('pagado'):
            uid = cob.get('unidad_id')
            u = units_map.get(uid)
            if u:
                coef = float(u.get('coeficiente', 0))
                cob['saldo_pendiente'] = round(total_mes * coef, 2)
    save(data)
    return jsonify({'success': True, 'gasto': g})

@app.route('/api/gastos/<gid>', methods=['DELETE'])
def api_del_gasto(gid):
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    data['gastos'] = [x for x in data['gastos'] if x['id'] != gid]
    # Recalculate saldos
    mes = datetime.now().strftime('%Y-%m')
    gastos_mes = [x for x in data['gastos'] if x.get('fecha','').startswith(mes)]
    total_mes = sum(float(x.get('monto',0)) for x in gastos_mes)
    units_map = {u['id']: u for u in data['unidades']}
    for cob in data['cobranzas']:
        if not cob.get('pagado'):
            uid = cob.get('unidad_id')
            u = units_map.get(uid)
            if u:
                coef = float(u.get('coeficiente', 0))
                cob['saldo_pendiente'] = round(total_mes * coef, 2)
    save(data)
    return jsonify({'success': True})

# ── cobranzas ─────────────────────────────────────────────────────────────────
@app.route('/cobranzas')
def cobranzas():
    if not auth(): return redirect(url_for('login'))
    data = ensure_edificios(load())
    cobs  = data.get('cobranzas', [])
    units = data.get('unidades', [])
    filtro = request.args.get('filtro', 'todos')
    # Recalculate saldos
    mes = datetime.now().strftime('%Y-%m')
    gastos_mes = [g for g in data.get('gastos', []) if g.get('fecha','').startswith(mes)]
    total_mes = sum(float(g.get('monto',0)) for g in gastos_mes)
    units_map = {u['id']: u for u in units}
    for cob in cobs:
        if not cob.get('pagado'):
            uid = cob.get('unidad_id')
            u = units_map.get(uid)
            if u:
                coef = float(u.get('coeficiente', 0))
                cob['saldo_pendiente'] = round(total_mes * coef, 2)
    if filtro == 'pendientes': visible = [c for c in cobs if not c.get('pagado')]
    elif filtro == 'validados': visible = [c for c in cobs if c.get('pagado')]
    else: visible = cobs
    total      = len(cobs)
    pagadas    = sum(1 for c in cobs if c.get('pagado'))
    pendientes = total - pagadas
    recaudado  = sum(float(c.get('monto_pagado',0)) for c in cobs if c.get('pagado'))
    total_deuda = sum(float(c.get('saldo_pendiente',0)) for c in cobs if not c.get('pagado'))
    return render_template('cobranzas.html',
        cobranzas=visible, all_cobs=cobs,
        total=total, pagadas=pagadas, pendientes=pendientes,
        recaudado=recaudado, total_deuda=total_deuda,
        total_mes=total_mes, filtro=filtro)

@app.route('/api/cobranzas/<uid>/toggle', methods=['POST'])
def api_toggle(uid):
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    for c in data['cobranzas']:
        if c.get('unidad_id') == uid:
            c['pagado'] = not c.get('pagado', False)
            if c['pagado']:
                c['fecha_pago'] = datetime.now().strftime('%d/%m/%Y %H:%M')
                mp = request.form.get('monto_pagado', c.get('saldo_pendiente', c.get('monto_pagado', 0)))
                c['monto_pagado'] = float(mp or 0)
                c['medio_pago'] = request.form.get('medio_pago', '')
                c['cuenta_destino'] = request.form.get('cuenta_destino', '')
            else:
                c['fecha_pago'] = None; c['monto_pagado'] = 0
            save(data)
            return jsonify({'success': True, 'pagado': c['pagado'],
                            'fecha_pago': c['fecha_pago'], 'monto_pagado': c['monto_pagado']})
    return jsonify({'error': 'No encontrado'}), 404

@app.route('/api/cobranzas/reset', methods=['POST'])
def api_reset_cobs():
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    for c in data['cobranzas']:
        c['pagado'] = False; c['fecha_pago'] = None; c['monto_pagado'] = 0
    save(data)
    return jsonify({'success': True})

@app.route('/api/cobranzas/recalc', methods=['POST'])
def api_recalc_saldos():
    """Recalculate all pending saldos based on current month gastos."""
    if not auth(): return jsonify({'error':'No autorizado'}), 401
    data = ensure_edificios(load())
    mes = datetime.now().strftime('%Y-%m')
    gastos_mes = [g for g in data.get('gastos', []) if g.get('fecha','').startswith(mes)]
    total_mes = sum(float(g.get('monto',0)) for g in gastos_mes)
    recalc_coef_by_edificio(data['unidades'], data['edificios'])
    units_map = {u['id']: u for u in data['unidades']}
    for cob in data['cobranzas']:
        if not cob.get('pagado'):
            uid = cob.get('unidad_id')
            u = units_map.get(uid)
            if u:
                coef = float(u.get('coeficiente', 0))
                cob['saldo_pendiente'] = round(total_mes * coef, 2)
    save(data)
    return jsonify({'success': True, 'total_mes': total_mes})

if __name__ == '__main__':
    app.run(debug=True, port=5000)
