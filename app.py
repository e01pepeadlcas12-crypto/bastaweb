from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from flask_socketio import SocketIO, join_room, emit
import random, string, json, os, threading, time
from gevent import monkey
monkey.patch_all()


# ==========================================================
# CONFIGURACIÓN BASE
# ==========================================================
app = Flask(__name__)
app.secret_key = "basta_secret_2025"
socketio = SocketIO(app, cors_allowed_origins="*")
timers_activos = {}
iniciando_partida = set()


sid_to_room = {}
sid_to_name = {}

STATE_FILE = "checkpoint.json"
state = {"salas": {}}


# ==========================================================
# FUNCIONES AUXILIARES
# ==========================================================
def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                data = json.load(f)
                if "salas" not in data:
                    data["salas"] = {}
                return data
        except json.JSONDecodeError:
            return {"salas": {}}
    return {"salas": {}}

# Cargamos el estado al iniciar
state = load_state()

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=4)


def generar_codigo():
    letras = string.ascii_uppercase + string.digits
    return ''.join(random.choices(letras, k=5))

# ==========================================================
# FUNCIÓN DE PUNTUACIÓN
# ==========================================================
def calcular_puntuaciones(codigo):
    sala = state["salas"].get(codigo)
    if not sala:
        return None

    respuestas_por_jugador = sala.get("respuestas_ronda", {})
    letra = sala.get("letra", "?").upper()
    
    jugadores = list(sala.get("puntuaciones", {}).keys())
    if not jugadores:
         jugadores = sala.get("jugadores", [])
             
    puntuaciones_ronda = {jugador: 0 for jugador in jugadores}
    
    # 1. Agrupar todas las respuestas válidas por categoría para checar duplicados
    respuestas_validas_por_categoria = {}
    
    for jugador, respuestas in respuestas_por_jugador.items():
        if jugador not in jugadores: continue
        for categoria, respuesta in respuestas.items():
            respuesta_limpia = respuesta.strip().upper()
            
            if respuesta_limpia and respuesta_limpia.startswith(letra):
                if categoria not in respuestas_validas_por_categoria:
                    respuestas_validas_por_categoria[categoria] = []
                respuestas_validas_por_categoria[categoria].append(respuesta_limpia)

    # 2. Calcular puntos para cada jugador
    for jugador, respuestas in respuestas_por_jugador.items():
        if jugador not in jugadores: continue
        for categoria, respuesta in respuestas.items():
            respuesta_limpia = respuesta.strip().upper()
            
            if respuesta_limpia and respuesta_limpia.startswith(letra):
                lista_respuestas = respuestas_validas_por_categoria.get(categoria, [])
                
                if lista_respuestas.count(respuesta_limpia) == 1:
                    puntuaciones_ronda[jugador] += 100
                elif lista_respuestas.count(respuesta_limpia) > 1:
                    puntuaciones_ronda[jugador] += 50

    # 3. Actualizar puntuaciones totales
    puntuaciones_totales = sala.get("puntuaciones", {j: 0 for j in jugadores})
    for jugador, puntos in puntuaciones_ronda.items():
        if jugador not in puntuaciones_totales:
            puntuaciones_totales[jugador] = 0
        puntuaciones_totales[jugador] += puntos
        
    sala["puntuaciones"] = puntuaciones_totales
    
    results_packet = {
        "ronda": sala.get("ronda_actual"),
        "scores_ronda": puntuaciones_ronda,
        "scores_total": puntuaciones_totales,
        "respuestas": respuestas_por_jugador 
    }
    return results_packet

# ==========================================================
# RUTAS PRINCIPALES
# ==========================================================
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/create")
def create_page():
    return render_template("crear_sala.html")

@app.route("/join")
def join_page():
    return render_template("unirse_sala.html")


@app.route("/create_room", methods=["POST"])
def create_room_route():
    try:
        if request.is_json:
            data = request.get_json()
            nombre = data.get("nombre", "Anfitrión")
            rondas = int(data.get("rondas", 1))
        else:
            nombre = request.form.get("nombre", "Anfitrión")
            rondas = int(request.form.get("rondas", 1))

        codigo = generar_codigo()

        state["salas"][codigo] = {
            "anfitrion": nombre,
            "jugadores": [nombre],
            "rondas": rondas,
            "estado": "espera",
            "puntuaciones": {nombre: 0},
            "respuestas_ronda": {},
            "ronda_actual": 1,
            "jugadores_listos": [nombre]
        }

        save_state(state)
        
        print(f"✅ Sala creada: {codigo} | Anfitrión: {nombre}")
        return jsonify({"codigo": codigo, "ok": True})


    except Exception as e:
        print(f"❌ Error al crear sala: {e}")
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/join_room", methods=["POST"])
def join_room_route():
    try:
        if request.is_json:
            data = request.get_json()
            nombre = data.get("nombre", "Jugador")
            codigo = data.get("codigo", "").strip().upper()
        else:
            nombre = request.form.get("nombre", "Jugador")
            codigo = request.form.get("codigo", "").strip().upper()

        if codigo not in state["salas"]:
            return jsonify({"ok": False, "error": "La sala no existe."}), 404

        if nombre in state["salas"][codigo]["jugadores"]:
            return jsonify({"ok": True, "codigo": codigo})

        state["salas"][codigo]["jugadores"].append(nombre)
        state["salas"][codigo]["puntuaciones"][nombre] = 0
        
        print(f"👥 Jugador {nombre} se unió a sala {codigo}")

        return jsonify({"ok": True, "codigo": codigo})

    except Exception as e:
        print(f"❌ Error al unirse: {e}")
        return jsonify({"ok": False, "error": str(e)}), 400
    

@app.route("/waiting/<codigo>")
def waiting_room(codigo):
    sala = state["salas"].get(codigo)

    if not sala:
        return "❌ Sala no encontrada", 404

    jugadores = sala.get("jugadores", [])
    anfitrion = sala["anfitrion"]
    
    ronda_actual = sala.get("ronda_actual", 1)
    total_rondas = sala.get("rondas", 1)
    fin_del_juego = ronda_actual > total_rondas

    return render_template(
        "waiting.html",
        jugadores=jugadores,
        anfitrion=anfitrion,
        codigo=codigo,
        puntuaciones=sala.get("puntuaciones", {}),
        fin_del_juego=fin_del_juego,
        jugadores_listos=sala.get("jugadores_listos", [])
    )


@app.route("/start/<codigo>")
def start_game(codigo):
    jugador = request.args.get("jugador")
    sala = state["salas"].get(codigo)

    if not sala:
        return "❌ Sala no encontrada", 404

    if sala.get("en_curso", False):
        return "⚠️ Ya hay una partida activa en esta sala. Espera a que termine."

    if len(sala["jugadores"]) < 2:
        return "⚠️ Debe haber al menos 2 jugadores para iniciar."

    anfitrion = sala.get("anfitrion")
    if jugador and jugador != anfitrion:
        return f"🚫 Solo el anfitrión ({anfitrion}) puede iniciar el juego.", 403

    letra = random.choice("ABCDEFGHIJKLMNÑOPQRSTUVWXYZ")
    sala["letra"] = letra
    
    ronda_actual = sala.get("ronda_actual", 1) 
    sala["ronda_actual"] = ronda_actual
    
    sala["basta"] = False
    sala["en_curso"] = True
    sala["tiempo_restante"] = 180
    sala["respuestas_ronda"] = {}
    sala["jugadores_listos"] = []
    save_state(state)

    print(f"🎯 Letra generada para sala {codigo} (Ronda {ronda_actual}): {letra}")

    socketio.emit("start_game", {"letra": letra, "codigo": codigo}, room=codigo)
    threading.Thread(target=temporizador_ronda, args=(codigo,)).start()
    
    return redirect(url_for("game", codigo=codigo))


@app.route("/game/<codigo>")
def game(codigo):
    if codigo not in state["salas"]:
        return "Sala no encontrada", 404

    sala = state["salas"][codigo]
    letra = sala.get("letra", "?")

    return render_template("game.html",
                           jugador=sala["anfitrion"],
                           codigo=codigo,
                           ronda=sala.get("ronda_actual", 1),
                           total_rondas=sala.get("rondas", 1),
                           letra=letra,
                           categorias=[
                               "Nombre", "Animal", "País o Ciudad", "Fruta", "Objeto",
                               "Color", "Profesión", "Canción", "Artista musical",
                               "Videojuego", "Marca"
                           ])



# ==========================================================
# FUNCIONES DE CONTROL DE TIEMPO
# ==========================================================
def temporizador_ronda(codigo):
    duracion = 180
    print(f"🕒 Temporizador iniciado para sala {codigo}")
    timers_activos[codigo] = True

    for s in range(duracion, 0, -1):
        if not timers_activos.get(codigo, True):
            print(f"⏹️ Temporizador cancelado para sala {codigo}")
            return
        
        sala = state["salas"].get(codigo, {})
        sala["tiempo_restante"] = s
        
        socketio.emit("update_timer", {"tiempo": s}, room=codigo)
        time.sleep(1)

    sala = state["salas"].get(codigo, {})
    if sala.get("basta_activado", False):
        print(f"⚠️ Ronda {codigo} ya terminada por ¡BASTA!, no iniciar conteo doble")
        return

    sala["basta_activado"] = True
    save_state(state)
    print(f"⏰ Tiempo agotado en sala {codigo}")
    socketio.emit("basta_triggered", {"motivo": "Tiempo agotado"}, room=codigo)
    threading.Thread(target=conteo_final, args=(codigo,)).start()


# ==========================================================
# EVENTOS SOCKETIO
# ==========================================================
@socketio.on("connect")
def on_connect():
    print("✅ Nuevo cliente conectado.")


@socketio.on("host_is_starting")
def handle_host_starting(data):
    jugador = data.get("jugador")
    if jugador:
        iniciando_partida.add(jugador)
        print(f"🚦 {jugador} está en transición para iniciar el juego...")


@socketio.on("player_ready")
def handle_player_ready(data):
    codigo = data.get("codigo")
    jugador = data.get("jugador")
    sala = state["salas"].get(codigo)
    
    if sala and jugador:
        if jugador not in sala.get("jugadores_listos", []):
            sala.setdefault("jugadores_listos", []).append(jugador)
            save_state(state)
            
            socketio.emit(
                "player_joined",
                {
                    "jugadores": sala["jugadores"],
                    "puntuaciones": sala.get("puntuaciones", {}),
                    "jugadores_listos": sala.get("jugadores_listos", [])
                },
                room=codigo
            )

@socketio.on("join_room_event")
def handle_join(data):
    codigo = data.get("codigo")
    jugador = data.get("jugador", "Invitado")

    sid_to_room[request.sid] = codigo
    sid_to_name[request.sid] = jugador
    join_room(codigo)

    sala = state["salas"].get(codigo)

    if sala:
        if jugador not in sala["jugadores"]:
            sala["jugadores"].append(jugador)
            if jugador not in sala["puntuaciones"]:
                sala["puntuaciones"][jugador] = 0
            save_state(state)
            
        iniciando_partida.discard(jugador)

        socketio.emit(
            "player_joined",
            {
                "jugadores": sala["jugadores"],
                "puntuaciones": sala.get("puntuaciones", {}),
                "jugadores_listos": sala.get("jugadores_listos", [])
            },
            room=codigo
        )

        socketio.emit(
            "restore_state",
            {
                "letra": sala.get("letra", "?"),
                "tiempo_restante": sala.get("tiempo_restante", 0),
                "ronda": sala.get("ronda_actual", 1)
            },
            room=request.sid
        )

    print(f"👥 {jugador} se unió a la sala {codigo}")


@socketio.on("disconnect")
def on_disconnect():
    sid = request.sid
    codigo = sid_to_room.pop(sid, None)
    jugador = sid_to_name.pop(sid, None)
    if not codigo:
        return

    sala = state["salas"].get(codigo)
    if not sala:
        return
        
    if jugador in iniciando_partida:
        print(f"⚠️ Ignorando desconexión temporal de {jugador} (iniciando partida)")
        return
        
    def verificar_salida():
        time.sleep(3)
        
        jugador_sigue_conectado = False
        for sid_activo, nombre_activo in sid_to_name.items():
            if nombre_activo == jugador and sid_to_room.get(sid_activo) == codigo:
                jugador_sigue_conectado = True
                break
        
        if jugador_sigue_conectado:
            return

        sala = state["salas"].get(codigo)
        if not sala:
            return

        anfitrion = sala.get("anfitrion")
        
        if jugador in sala.get("jugadores_listos", []):
            sala["jugadores_listos"].remove(jugador)

        if jugador == anfitrion:
            print(f"👋 ANFITRIÓN {jugador} salió. Eliminando sala {codigo}.")
            socketio.emit("host_left", {"mensaje": "El anfitrión salió de la sala"}, room=codigo)
            
            timers_activos[codigo] = False
            if codigo in state["salas"]:
                del state["salas"][codigo]
            save_state(state)

        elif jugador in sala["jugadores"]:
            sala["jugadores"].remove(jugador)
            save_state(state)
            socketio.emit("player_joined", {
                "jugadores": sala["jugadores"],
                "puntuaciones": sala.get("puntuaciones", {}),
                "jugadores_listos": sala.get("jugadores_listos", [])
            }, room=codigo)
            print(f"👋 {jugador} salió definitivamente de la sala {codigo}")

            if len(sala["jugadores"]) == 0:
                print(f"🗑️ Eliminando sala {codigo} (sin jugadores)")
                timers_activos[codigo] = False
                if codigo in state["salas"]:
                    del state["salas"][codigo]
                save_state(state)

    threading.Thread(target=verificar_salida).start()

@socketio.on("basta_pressed")
def handle_basta(data):
    codigo = data.get("codigo")
    sala = state["salas"].get(codigo)

    if sala and not sala.get("basta_activado", False):
        sala["basta_activado"] = True
        save_state(state)
        timers_activos[codigo] = False
        print(f"✋ ¡BASTA! recibido en sala {codigo}")
        socketio.emit("basta_triggered", {"motivo": "Jugador presionó ¡BASTA!"}, room=codigo)
        threading.Thread(target=conteo_final, args=(codigo,)).start()
    else:
        print(f"⚠️ ¡BASTA! ignorado: ya había sido activado para sala {codigo}")


@socketio.on("rejoin_room_event")
def handle_rejoin(data):
    codigo = data.get("codigo")
    jugador = data.get("jugador")
    
    sid_to_room[request.sid] = codigo
    sid_to_name[request.sid] = jugador
    join_room(codigo)
    
    iniciando_partida.discard(jugador)
    
    print(f"🔄 Jugador {jugador} se reconectó a la sala {codigo}")

    sala = state["salas"].get(codigo, {})
    if sala:
        socketio.emit("restore_state", {
            "letra": sala.get("letra", "?"),
            "tiempo_restante": sala.get("tiempo_restante", 0),
            "ronda": sala.get("ronda_actual", 1)
        }, room=request.sid)

@socketio.on("enviar_respuestas")
def handle_enviar_respuestas(data):
    codigo = data.get("codigo")
    jugador = data.get("jugador")
    respuestas = data.get("respuestas")
    
    sala = state["salas"].get(codigo)
    if sala and jugador:
        if "respuestas_ronda" not in sala:
            sala["respuestas_ronda"] = {}
        sala["respuestas_ronda"][jugador] = respuestas
        save_state(state)
        print(f"📋 Respuestas recibidas de {jugador} en sala {codigo}")

def conteo_final(codigo):
    for s in range(5, 0, -1):
        socketio.emit("update_timer", {"tiempo": s, "fase": "basta"}, room=codigo)
        time.sleep(1)
    
    results_packet = calcular_puntuaciones(codigo)
    
    sala = state["salas"].get(codigo)
    if not sala: return

    ronda_actual = sala.get("ronda_actual", 1)
    total_rondas = sala.get("rondas", 1)
    
    fin_del_juego = False
    if ronda_actual >= total_rondas:
        fin_del_juego = True
        sala["en_curso"] = False
    else:
        sala["ronda_actual"] = ronda_actual + 1
        sala["en_curso"] = False

    if results_packet:
        results_packet["fin_del_juego"] = fin_del_juego
        results_packet["proxima_ronda"] = sala.get("ronda_actual")
        socketio.emit("round_results", results_packet, room=codigo)
    
    sala["basta_activado"] = False
    sala["respuestas_ronda"] = {}
    save_state(state)
    print(f"🏁 Ronda {ronda_actual} terminada en sala {codigo}")


# ==========================================================
# EJECUCIÓN LOCAL
# ==========================================================
if __name__ == "__main__":
    print("🚀 Servidor Flask-SocketIO ejecutándose con Gevent en http://127.0.0.1:8081")
    socketio.run(app, host="0.0.0.0", port=8081, debug=True, use_reloader=False)