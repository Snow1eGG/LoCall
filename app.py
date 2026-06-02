from flask import Flask, render_template, request, redirect, session
from flask_socketio import SocketIO, emit
from flask_socketio import join_room, leave_room
import csv
import socket
import time
import secrets
import uuid

MASTER_KEY = secrets.token_hex(16)

app = Flask(__name__)
app.secret_key = "locall_secret"
socketio = SocketIO(app)
user_sockets = {}
users = {}
chat_history = []
user_states = {}

communities = {}
community_counter = 1
network_roles = {}
online_users = set()

def get_local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("8.8.8.8", 80))
    ip = s.getsockname()[0]
    s.close()
    return ip

# загрузка пользователей
with open("users.csv", newline='', encoding="utf-8") as f:
    reader = csv.DictReader(f)
    for row in reader:
        users[row["username"]] = {
            "username": row["username"],
            "password": row["password"],
        }
def broadcast_users_for_community():
    result = []

    for u in online_users:
        result.append({
            "username": u,
            "role": network_roles.get(u, "user")
        })

    socketio.emit("users_for_community", result)

@app.route("/", methods=["GET", "POST"])
def login():
    error = None

    if request.method == "POST":
        username = request.form["username"]
        password = request.form["password"]

        user = users.get(username)

        # проверка логина и пароля
        if not user or user["password"] != password:
            error = "Неверное имя пользователя или пароль"
            return render_template("login.html", error=error)

        # успешный вход
        session["username"] = username

        return redirect("/home")

    return render_template("login.html", error=error)

@app.route("/chat")
def chat():
    username = session.get("username")

    if not username:
        return redirect("/")

    role = network_roles.get(username, "user")

    server_ip = get_local_ip()

    print("NETWORK ROLES:", network_roles)
    print("ROLE FOR", username, "=", role)

    return render_template(
        "chat.html",
        server_ip=server_ip,
        role=role,
        username=username
    )

def get_user_communities(username):
    result = []
    for c in communities.values():
        if username in c["members"]:
            result.append({
                "id": c["id"],
                "name": c["name"],
                "description": c["description"],
                "creator": c["creator"]   # ← обязательно
            })
    return result

def update_users():
    socketio.emit("user_list", [
        {"username": u, "role": network_roles.get(u, "user")}
        for u in online_users
    ])

@app.route("/home")
def home():
    if "username" not in session:
        return redirect("/")

    return render_template("home.html",
                           username=session["username"])

@app.route("/create_network")
def create_network():

    if "username" not in session:
        return redirect("/")

    username = session["username"]

    # назначаем роль
    network_roles[username] = "founder"

    # сохраняем роль в session тоже
    session["role"] = "founder"

    print("FOUNDER SET:", username)

    return redirect("/chat?first=1")
    
  
@app.route("/join_network")
def join_network():

    if "username" not in session:
        return redirect("/")

    username = session["username"]

    network_roles[username] = "user"

    session["role"] = "user"

    return redirect("/chat")



@socketio.on("connect")
def on_connect():
    username = session.get("username")

    if not username:
        return  # ❗ СНАЧАЛА проверка!

    user_sockets[username] = request.sid
    online_users.add(username)

    update_users()
    broadcast_users_for_community()

    socketio.emit("users_for_community", [
        {
            "username": u,
            "role": network_roles.get(u, "user"),
            "online": u in online_users
        } for u in users
    ])
    
    if username not in user_states:
        user_states[username] = {
            "muted": False,
            "restricted": False
        }

    join_msg = {
        "id": str(uuid.uuid4()),
        "type": "system",
        "text": f"{username} присоединился(-ась) к сети"
    }

    chat_history.append(join_msg)
    emit("message", join_msg, broadcast=True)

def can_edit(user, community):
    role = network_roles.get(user, "user")

    if role == "founder":
        return True

    if user == community["creator"]:
        return True

    return False

@socketio.on("get_history")
def get_history():
    emit("history_full", chat_history)

@socketio.on("disconnect")
def on_disconnect():
    update_users()
    username = session.get("username")

    online_users.discard(username)

    emit("user_list", [
        {"username": u, "role": network_roles.get(u, "user")}
        for u in online_users
    ], broadcast=True)

    if not username:
        return

    broadcast_users_for_community()

    leave_msg = {
        "id": str(uuid.uuid4()),
        "type": "system",
        "text": f"{username} покинул(-а) сеть"
    }

    chat_history.append(leave_msg)
    emit("message", leave_msg, broadcast=True)

last_message_time = {}

@socketio.on("mute_user")
def mute_user(data):
    pass

@socketio.on("get_users_for_mail")
def get_users_for_mail():
    result = []

    for u in online_users:
        result.append({
            "username": u,
            "role": network_roles.get(u, "user"),
            "online": True
        })

    emit("users_for_mail", result)

@socketio.on("send_file_request")
def send_file_request(data):
    sender = session.get("username")

    request_data = {
        "id": str(uuid.uuid4()),
        "from": sender,
        "to": data["receivers"],
        "title": data["title"],
        "text": data["text"],
        "file_count": len(data.get("files", []))
    }

    # отправляем каждому получателю
    for user in data["receivers"]:
        sid = user_sockets.get(user)
        if sid:
            emit("incoming_file_request", request_data, room=sid)

@socketio.on("file_response")
def file_response(data):
    sender = data["to"]
    sid = user_sockets.get(sender)

    if sid:
        emit("file_response_result", {
            "id": data["id"],
            "status": data["status"],  # accepted / declined
            "from": session.get("username")
        }, room=sid)

@socketio.on("webrtc_signal")
def webrtc_signal(data):
    target = data["to"]
    sid = user_sockets.get(target)

    if sid:
        emit("webrtc_signal", {
            **data,
            "from": session.get("username")
        }, room=sid)



@socketio.on("toggle_mute")
def toggle_mute(data):
    target = data["username"]
    actor = session.get("username")
    actor_role = network_roles.get(actor, "user")

    # ❌ нельзя мутить самого себя
    if target == actor:
        return

    # ❌ только модератор и основатель могут мутить
    if actor_role not in ["moderator", "founder"]:
        return

    target_role = network_roles.get(target, "user")

    # ❌ модератор не может мутить основателя
    if target_role == "founder" and actor_role != "founder":
        return

    # ❌ модератор не может мутить другого модератора (по желанию)
    if target_role == "moderator" and actor_role != "founder":
        return

    # создаём состояние
    if target not in user_states:
        user_states[target] = {"muted": False, "restricted": False}

    # если включили mute → снимаем restricted
    new_state = not user_states[target]["muted"]
    user_states[target]["muted"] = new_state

    if new_state:
        user_states[target]["restricted"] = False

    emit("user_state_update", {
        "username": target,
        "muted": user_states[target]["muted"],
        "restricted": user_states[target]["restricted"]
    }, broadcast=True)

    emit("notify", {
        "type": "mute",
        "status": user_states[target]["muted"]
    }, room=user_sockets.get(target))

@socketio.on("toggle_restrict")
def toggle_restrict(data):
    target = data["username"]
    actor = session.get("username")
    actor_role = network_roles.get(actor, "user")

    # ❌ защита
    if target == actor:
        return

    if actor_role not in ["moderator", "founder"]:
        return

    target_role = network_roles.get(target, "user")

    if target_role == "founder" and actor_role != "founder":
        return

    if target_role == "moderator" and actor_role != "founder":
        return

    if target not in user_states:
        user_states[target] = {"muted": False, "restricted": False}

    # 🔄 переключаем
    new_state = not user_states[target]["restricted"]

    user_states[target]["restricted"] = new_state

    # ❗ если включили restricted → снимаем mute
    if new_state:
        user_states[target]["muted"] = False

    # обновляем всем
    emit("user_state_update", {
        "username": target,
        "muted": user_states[target]["muted"],
        "restricted": user_states[target]["restricted"]
    }, broadcast=True)

    # уведомление пользователю
    emit("notify", {
        "type": "restrict",
        "status": new_state
    }, room=user_sockets.get(target))

@socketio.on("create_community")
def create_community(data):
    global community_counter

    creator = session.get("username")
    # если founder ещё не существует — создатель становится founder
    role = network_roles.get(creator, "user")

    #if role not in ["moderator", "founder"]:
        #return

    name = data["name"]
    description = data["description"]
    members = data["members"]

    # создатель всегда внутри
    if creator not in members:
        members.append(creator)

    community_id = str(community_counter)
    community_counter += 1

    communities[community_id] = {
        "id": community_id,
        "name": name,
        "description": description,
        "members": members,
        "creator": creator,
        "messages": []
    }
    
    if users.get(creator):
        users[creator]["crewcreator"] = True

    # обновляем список у всех участников (включая создателя)
    for user in members:
        if user in user_sockets:
            emit("communities_list", get_user_communities(user),
                 room=user_sockets[user])

@socketio.on("edit_community")
def edit_community(data):
    cid = data["id"]
    user = session.get("username")

    community = communities.get(cid)
    if not community:
        return

    if not can_edit(user, community):
        return

    old_members = set(community["members"])
    
    # founder всегда должен быть в участниках
    founder = None
    for u, role in network_roles.items():
        if role == "founder":
            founder = u
            break
    
    new_members = data["members"]
    if founder and founder not in new_members:
        new_members.append(founder)
    
    # создатель сообщества тоже должен остаться
    if community["creator"] not in new_members:
        new_members.append(community["creator"])

    community["name"] = data["name"]
    community["description"] = data["description"]
    community["members"] = new_members

    # уведомляем исключённых
    removed = old_members - set(new_members)
    for u in removed:
        sid = user_sockets.get(u)
        if sid:
            socketio.emit("community_kicked", {"community_id": cid}, room=sid)

@socketio.on("get_communities")
def get_communities():
    username = session.get("username")

    if not username:
        return

    emit("communities_list", get_user_communities(username))

@socketio.on("get_founder_name")
def get_founder_name():

    founder = None

    for username, role in network_roles.items():
        if role == "founder":
            founder = username
            break

    if founder:
        emit("founder_name", founder)

@socketio.on("join_community")
def join_community(data):
    cid = data["id"]
    username = session.get("username")

    if cid not in communities:
        return

    if username not in communities[cid]["members"]:
        return

    join_room(cid)

    emit("joined_community", {
        "id": cid,
        "name": communities[cid]["name"],
        "creator": communities[cid]["creator"]
    })

    emit("community_history", communities[cid]["messages"])

@socketio.on("get_users_for_community")
def get_users_for_community():
    result = []

    for u in online_users:
        result.append({
            "username": u,
            "role": network_roles.get(u, "user"),
            "online": True
        })

    emit("users_for_community", result)

@socketio.on("get_community_data")
def get_community_data(data):
    cid = data["id"]
    community = communities.get(cid)

    if not community:
        return

    emit("community_data", {
        "id": cid,
        "name": community["name"],
        "description": community["description"],
        "members": community["members"]
    })

@socketio.on("send_message")
def handle_message(data):
    username = session.get("username")
    role = network_roles.get(username, "user")
    community_id = data.get("community_id")
    print("MESSAGE RECEIVED", data)
    if not username:
        print("❌ НЕТ USERNAME")
        return

    # ------------------ COMMUNITY ------------------
    if community_id:
        if community_id not in communities:
            return

        if username not in communities[community_id]["members"]:
            return

        msg = {
            "id": str(uuid.uuid4()),
            "type": "chat",
            "text": data["text"][:150],
            "sender": username,
            "role": role,
            "reply": data.get("reply"),
            "reply_to_user": data.get("reply_to_user")
        }

        communities[community_id]["messages"].append(msg)

        emit("community_message", msg, room=community_id)
        return

    # ------------------ GLOBAL ------------------

    if user_states.get(username, {}).get("muted"):
        return

    if user_states.get(username, {}).get("restricted"):
        return

    now = time.time()
    if username in last_message_time:
        if now - last_message_time[username] < 5:
            return

    last_message_time[username] = now

    msg = {
        "id": str(uuid.uuid4()),
        "type": "chat",
        "text": data["text"][:150],
        "sender": username,
        "role": role,
        "reply": data.get("reply"),
        "reply_to_user": data.get("reply_to_user")
    }

    chat_history.append(msg)
    print(">>> ОТПРАВЛЯЮ:", msg)
    emit("message", msg, broadcast=True)

if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=5000)
