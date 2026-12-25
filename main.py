from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi import Request, WebSocket, WebSocketDisconnect
from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, EmailStr
from typing import Optional
from dotenv import load_dotenv
from pwdlib import PasswordHash
from datetime import datetime, timedelta, timezone
import jwt
import os
import psycopg2
from psycopg2.extras import RealDictCursor

load_dotenv()
templates = Jinja2Templates(directory="templates")
# ==========================================
# CONFIGURATION
# ==========================================

JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60

password_hash = PasswordHash.recommended()
security = HTTPBearer(auto_error=False)


# ==========================================
# DATABASE CONNECTION
# ==========================================

def get_db_connection():
    return psycopg2.connect(
        dbname=os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        host=os.getenv("DB_HOST"),
        port=os.getenv("DB_PORT")
    )


# ==========================================
# FASTAPI APPLICATION
# ==========================================
app = FastAPI(
    title="Krikbuzz Live",
    description="Live Cricket Match Centre with AI",
    version="2.0.0"
)
app.mount("/static", StaticFiles(directory="static"), name="static")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ==========================================
# WEBSOCKET CONNECTION MANAGER
# ==========================================
class ConnectionManager:

    def __init__(self):
        self.active_connections = {}
        self.chat_connections = []

    async def connect(self, websocket: WebSocket, match_id=None):
        await websocket.accept()

        if match_id is None:
            self.chat_connections.append(websocket)
        else:
            if match_id not in self.active_connections:
                self.active_connections[match_id] = []

            self.active_connections[match_id].append(websocket)

    def disconnect(self, websocket: WebSocket, match_id=None):
        if match_id is None:
            if websocket in self.chat_connections:
                self.chat_connections.remove(websocket)
        else:
            if match_id in self.active_connections:
                if websocket in self.active_connections[match_id]:
                    self.active_connections[match_id].remove(websocket)

                if not self.active_connections[match_id]:
                    del self.active_connections[match_id]

    async def broadcast(self, *args):
        if len(args) == 1:
            connections = self.chat_connections
            message = args[0]
        else:
            match_id, message = args
            connections = self.active_connections.get(match_id, [])

        for connection in connections.copy():
            try:
                await connection.send_json(message)
            except Exception:
                if connections is self.chat_connections:
                    self.disconnect(connection)
                else:
                    self.disconnect(connection, match_id)


manager = ConnectionManager()
# ==========================================
# REAL TIME CHAT WEBSOCKET
# ==========================================

@app.websocket("/ws/chat")
async def websocket_chat(websocket: WebSocket):

    await manager.connect(websocket)

    try:
        while True:
            message = await websocket.receive_text()

            await manager.broadcast({
                "username": "Live User",
                "message": message,
                "time": datetime.now(timezone.utc).isoformat()
            })

    except WebSocketDisconnect:
        manager.disconnect(websocket)
# ==========================================
# DATABASE TABLES AND MIGRATIONS
# ==========================================

def create_tables():

    conn = get_db_connection()
    cur = conn.cursor()

    try:
        # USERS TABLE
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                name VARCHAR(100) NOT NULL,
                email VARCHAR(150) UNIQUE NOT NULL,
                password_hash VARCHAR(255),
                role VARCHAR(20) NOT NULL DEFAULT 'fan',
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ DEFAULT NOW()
            )
        """)

        cur.execute("""
            ALTER TABLE users
            ADD COLUMN IF NOT EXISTS password_hash VARCHAR(255)
        """)

        cur.execute("""
            ALTER TABLE users
            ADD COLUMN IF NOT EXISTS role VARCHAR(20) DEFAULT 'fan'
        """)

        cur.execute("""
            ALTER TABLE users
            ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE
        """)

        cur.execute("""
            ALTER TABLE users
            ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW()
        """)

        cur.execute("""
            UPDATE users
            SET role = 'fan'
            WHERE role IS NULL
        """)

        cur.execute("""
            UPDATE users
            SET is_active = TRUE
            WHERE is_active IS NULL
        """)

        cur.execute("""
            ALTER TABLE users
            ALTER COLUMN role SET DEFAULT 'fan',
            ALTER COLUMN role SET NOT NULL,
            ALTER COLUMN is_active SET DEFAULT TRUE,
            ALTER COLUMN is_active SET NOT NULL
        """)

        # MATCHES TABLE
        cur.execute("""
            CREATE TABLE IF NOT EXISTS matches (
                id SERIAL PRIMARY KEY,
                team1 VARCHAR(100) NOT NULL,
                team2 VARCHAR(100) NOT NULL,
                status VARCHAR(50) DEFAULT 'Upcoming',
                venue VARCHAR(150)
            )
        """)

        cur.execute("""
            ALTER TABLE matches
            ADD COLUMN IF NOT EXISTS venue VARCHAR(150)
        """)

               # BALLS TABLE
        cur.execute("""
            CREATE TABLE IF NOT EXISTS balls (
                id SERIAL PRIMARY KEY,
                match_id INTEGER REFERENCES matches(id),
                over_number INTEGER NOT NULL,
                ball_number INTEGER NOT NULL,
                runs INTEGER DEFAULT 0,
                wicket BOOLEAN DEFAULT FALSE,
                description TEXT
            )
        """)

        # BALL SEQUENCE MIGRATION
        cur.execute("""
            ALTER TABLE balls
            ADD COLUMN IF NOT EXISTS seq INTEGER
        """)

        cur.execute("""
            WITH ranked AS (
                SELECT id,
                ROW_NUMBER() OVER (
                    PARTITION BY match_id
                    ORDER BY over_number, ball_number, id
                ) AS new_seq
                FROM balls
            )
            UPDATE balls b
            SET seq = ranked.new_seq
            FROM ranked
            WHERE b.id = ranked.id
            AND b.seq IS NULL
        """)

        cur.execute("""
            ALTER TABLE balls
            ALTER COLUMN seq SET NOT NULL
        """)

        cur.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_balls_match_seq
            ON balls(match_id, seq)
        """)

        # PREDICTIONS TABLE
        cur.execute("""
            CREATE TABLE IF NOT EXISTS predictions (
                id SERIAL PRIMARY KEY,
                match_id INTEGER REFERENCES matches(id),
                predicted_winner VARCHAR(100),
                confidence FLOAT
            )
        """)

        # CREATE ADMIN ACCOUNT FROM ENVIRONMENT
        admin_email = os.getenv("ADMIN_EMAIL")
        admin_password = os.getenv("ADMIN_PASSWORD")
        admin_name = os.getenv("ADMIN_NAME", "Krikbuzz Admin")

        if admin_email and admin_password:

            if len(admin_password) < 12:
                raise ValueError(
                    "ADMIN_PASSWORD must contain at least 12 characters"
                )

            hashed_password = password_hash.hash(admin_password)

            cur.execute("""
                INSERT INTO users
                (name, email, password_hash, role, is_active)
                VALUES (%s, %s, %s, 'admin', TRUE)
                ON CONFLICT (email)
                DO UPDATE SET
                    name = EXCLUDED.name,
                    password_hash = EXCLUDED.password_hash,
                    role = 'admin',
                    is_active = TRUE
            """, (
                admin_name,
                admin_email.lower().strip(),
                hashed_password
            ))

        elif admin_email or admin_password:
            raise ValueError(
                "Set both ADMIN_EMAIL and ADMIN_PASSWORD"
            )

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        cur.close()
        conn.close()


# ==========================================
# STARTUP
# ==========================================

@app.on_event("startup")
def startup():

    if not JWT_SECRET_KEY or len(JWT_SECRET_KEY) < 32:
        raise RuntimeError(
            "JWT_SECRET_KEY must be set and at least 32 characters long"
        )

    create_tables()


# ==========================================
# REQUEST MODELS
# ==========================================

class SignupRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class MatchCreate(BaseModel):
    team1: str
    team2: str
    venue: Optional[str] = None


class MatchStatus(BaseModel):
    status: str


class BallCreate(BaseModel):
    match_id: int
    over_number: int
    ball_number: int
    runs: int = 0
    wicket: bool = False
    description: Optional[str] = None


class PredictionCreate(BaseModel):
    match_id: int
    predicted_winner: str
    confidence: float = Field(default=50.0, ge=0, le=100)


class ChatCreate(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


# ==========================================
# USER HELPER
# ==========================================

def safe_user(user):
    return {
        "id": user["id"],
        "name": user["name"],
        "email": user["email"],
        "role": user["role"],
        "is_active": user["is_active"],
        "created_at": user["created_at"]
    }


# ==========================================
# JWT TOKEN GENERATION
# ==========================================

def create_access_token(user_id):

    expire = datetime.now(timezone.utc) + timedelta(
        minutes=ACCESS_TOKEN_EXPIRE_MINUTES
    )

    payload = {
        "sub": str(user_id),
        "exp": expire,
        "iat": datetime.now(timezone.utc)
    }

    token = jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM
    )

    return token


# ==========================================
# CURRENT USER AUTHENTICATION
# ==========================================

def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)
):

    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"}
        )

    token = credentials.credentials

    try:
        payload = jwt.decode(
            token,
            JWT_SECRET_KEY,
            algorithms=[JWT_ALGORITHM]
        )

        user_id = int(payload["sub"])

    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"}
        )

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("""
            SELECT id, name, email, role, is_active, created_at
            FROM users
            WHERE id = %s
        """, (user_id,))

        user = cur.fetchone()

        if not user or not user["is_active"]:
            raise HTTPException(
                status_code=401,
                detail="User account not found or inactive"
            )

        return user

    finally:
        cur.close()
        conn.close()


# ==========================================
# ADMIN ROLE VERIFICATION
# ==========================================

def get_admin_user(
    current_user=Depends(get_current_user)
):

    if current_user["role"] != "admin":
        raise HTTPException(
            status_code=403,
            detail="Admin access required"
        )

    return current_user


# ==========================================
# HOME API
# ==========================================

@app.get("/")
def home(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={}
    )


# YAHAN DASHBOARD CODE PASTE KARO
@app.get("/dashboard")
def dashboard_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={"request": request}
    )

# ==========================================
# HEALTH API
# ==========================================

@app.get("/api/health")
def health():

    try:
        conn = get_db_connection()
        conn.close()

        return {
            "status": "ok",
            "database": "connected"
        }

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Database connection failed"
        )


# ==========================================
# SIGNUP API
# ==========================================

@app.post("/api/auth/signup", status_code=201)
def signup(data: SignupRequest):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        hashed_password = password_hash.hash(data.password)

        cur.execute("""
            INSERT INTO users
            (name, email, password_hash, role, is_active)
            VALUES (%s, %s, %s, 'fan', TRUE)
            RETURNING id, name, email, role, is_active, created_at
        """, (
            data.name.strip(),
            str(data.email).lower().strip(),
            hashed_password
        ))

        user = cur.fetchone()
        conn.commit()

        token = create_access_token(user["id"])

        return {
            "message": "Signup successful",
            "user": safe_user(user),
            "access_token": token,
            "token_type": "bearer"
        }

    except psycopg2.IntegrityError:
        conn.rollback()

        raise HTTPException(
            status_code=409,
            detail="Email already registered"
        )

    finally:
        cur.close()
        conn.close()


# ==========================================
# LOGIN API
# ==========================================

@app.post("/api/auth/login")
def login(data: LoginRequest):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("""
            SELECT *
            FROM users
            WHERE email = %s
        """, (str(data.email).lower().strip(),))

        user = cur.fetchone()

        if not user or not user["password_hash"]:
            raise HTTPException(
                status_code=401,
                detail="Invalid email or password"
            )

        if not password_hash.verify(
            data.password,
            user["password_hash"]
        ):
            raise HTTPException(
                status_code=401,
                detail="Invalid email or password"
            )

        if not user["is_active"]:
            raise HTTPException(
                status_code=403,
                detail="Account is inactive"
            )

        token = create_access_token(user["id"])

        return {
            "message": "Login successful",
            "user": safe_user(user),
            "access_token": token,
            "token_type": "bearer"
        }

    finally:
        cur.close()
        conn.close()


# ==========================================
# CURRENT USER PROFILE
# ==========================================

@app.get("/api/auth/me")
def get_my_profile(current_user=Depends(get_current_user)):

    return {
        "message": "User profile fetched successfully",
        "user": safe_user(current_user)
    }


# ==========================================
# ADMIN DASHBOARD
# ==========================================

@app.get("/api/admin/dashboard")
def admin_dashboard(admin=Depends(get_admin_user)):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("SELECT COUNT(*) AS total_users FROM users")
        users = cur.fetchone()

        cur.execute("SELECT COUNT(*) AS total_matches FROM matches")
        matches = cur.fetchone()

        return {
            "message": "Welcome to Admin Dashboard",
            "admin": safe_user(admin),
            "total_users": users["total_users"],
            "total_matches": matches["total_matches"]
        }

    finally:
        cur.close()
        conn.close()


# ==========================================
# GET ALL USERS - ADMIN ONLY
# ==========================================

@app.get("/api/users")
def get_users(admin=Depends(get_admin_user)):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("""
            SELECT id, name, email, role, is_active, created_at
            FROM users
            ORDER BY id
        """)

        return cur.fetchall()

    finally:
        cur.close()
        conn.close()


# ==========================================
# GET ALL MATCHES
# ==========================================

@app.get("/api/matches")
def get_matches():

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("SELECT * FROM matches ORDER BY id DESC")
        return cur.fetchall()

    finally:
        cur.close()
        conn.close()


# ==========================================
# CREATE MATCH - ADMIN ONLY
# ==========================================

@app.post("/api/matches")
def create_match(
    match: MatchCreate,
    admin=Depends(get_admin_user)
):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("""
            INSERT INTO matches (team1, team2, venue)
            VALUES (%s, %s, %s)
            RETURNING *
        """, (match.team1, match.team2, match.venue))

        result = cur.fetchone()
        conn.commit()

        return result

    finally:
        cur.close()
        conn.close()


# ==========================================
# GET MATCH BY ID
# ==========================================

@app.get("/api/matches/{match_id}")
def get_match(match_id: int):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute(
            "SELECT * FROM matches WHERE id = %s",
            (match_id,)
        )

        match = cur.fetchone()

        if not match:
            raise HTTPException(
                status_code=404,
                detail="Match not found"
            )

        return match

    finally:
        cur.close()
        conn.close()


# ==========================================
# UPDATE MATCH STATUS - ADMIN ONLY
# ==========================================

@app.put("/api/matches/{match_id}/status")
def update_match_status(
    match_id: int,
    data: MatchStatus,
    admin=Depends(get_admin_user)
):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("""
            UPDATE matches
            SET status = %s
            WHERE id = %s
            RETURNING *
        """, (data.status, match_id))

        result = cur.fetchone()
        conn.commit()

        if not result:
            raise HTTPException(
                status_code=404,
                detail="Match not found"
            )

        return result

    finally:
        cur.close()
        conn.close()


# ==========================================
# ADD BALL - ADMIN ONLY
# ==========================================

@app.post("/api/balls")
async def add_ball(
    ball: BallCreate,
    admin=Depends(get_admin_user)
):
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute(
            "SELECT id FROM matches WHERE id = %s FOR UPDATE",
            (ball.match_id,)
        )

        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Match not found")

        cur.execute("""
            SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq
            FROM balls
            WHERE match_id = %s
        """, (ball.match_id,))

        next_seq = cur.fetchone()["next_seq"]

        cur.execute("""
            INSERT INTO balls
            (match_id, over_number, ball_number, runs, wicket, description, seq)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING *
        """, (
            ball.match_id, ball.over_number, ball.ball_number,
            ball.runs, ball.wicket, ball.description, next_seq
        ))

        result = cur.fetchone()
        conn.commit()

        await manager.broadcast({
            "type": "LIVE_SCORE_UPDATE",
            "match_id": ball.match_id,
            "over": ball.over_number,
            "ball": ball.ball_number,
            "runs": ball.runs,
            "wicket": ball.wicket,
            "description": ball.description,
            "seq": next_seq
        })

        return result

    except Exception:
        conn.rollback()
        raise

    finally:
        cur.close()
        conn.close()


@app.get("/api/matches/{match_id}/balls")
def replay_balls(match_id: int, since: int = 0):
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("""
            SELECT *
            FROM balls
            WHERE match_id = %s AND seq > %s
            ORDER BY seq ASC
        """, (match_id, since))

        return {
            "match_id": match_id,
            "balls": cur.fetchall()
        }

    finally:
        cur.close()
        conn.close()

@app.websocket("/ws/live/{match_id}")
async def websocket_live_score(websocket: WebSocket, match_id: int):

    await manager.connect(websocket, match_id)

    try:
        while True:
            await websocket.receive_text()

    except WebSocketDisconnect:
        manager.disconnect(websocket, match_id)
# ==========================================
# GET BALLS
# ==========================================
@app.get("/api/balls/{match_id}")
def get_balls(match_id: int):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("""
            SELECT * FROM balls
            WHERE match_id = %s
            ORDER BY over_number, ball_number
        """, (match_id,))

        return cur.fetchall()

    finally:
        cur.close()
        conn.close()


# ==========================================
# LIVE SCORE
# ==========================================

@app.get("/api/live-score/{match_id}")
def live_score(match_id: int):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute(
            "SELECT * FROM matches WHERE id = %s",
            (match_id,)
        )

        match = cur.fetchone()

        if not match:
            raise HTTPException(
                status_code=404,
                detail="Match not found"
            )

        cur.execute("""
            SELECT
                COALESCE(SUM(runs), 0) AS total_runs,
                COUNT(*) FILTER (
                    WHERE wicket = TRUE
                ) AS wickets,
                COUNT(*) AS total_balls
            FROM balls
            WHERE match_id = %s
        """, (match_id,))

        score = cur.fetchone()

        return {
            "match": match,
            "total_runs": score["total_runs"],
            "wickets": score["wickets"],
            "total_balls": score["total_balls"],
            "status": match["status"]
        }

    finally:
        cur.close()
        conn.close()


# ==========================================
# CREATE PREDICTION - AUTHENTICATED USERS
# ==========================================

@app.post("/api/predictions")
def create_prediction(
    prediction: PredictionCreate,
    current_user=Depends(get_current_user)
):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute(
            "SELECT id FROM matches WHERE id = %s",
            (prediction.match_id,)
        )

        if not cur.fetchone():
            raise HTTPException(
                status_code=404,
                detail="Match not found"
            )

        cur.execute("""
            INSERT INTO predictions
            (match_id, predicted_winner, confidence)
            VALUES (%s, %s, %s)
            RETURNING *
        """, (
            prediction.match_id,
            prediction.predicted_winner,
            prediction.confidence
        ))

        result = cur.fetchone()
        conn.commit()

        return result

    except Exception:
        conn.rollback()
        raise

    finally:
        cur.close()
        conn.close()

# ==========================================
# GET PREDICTIONS
# ==========================================

@app.get("/api/predictions/{match_id}")
def get_predictions(match_id: int):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("""
            SELECT * FROM predictions
            WHERE match_id = %s
            ORDER BY id DESC
        """, (match_id,))

        return cur.fetchall()

    finally:
        cur.close()
        conn.close()


# ==========================================
# GET CHAT MESSAGES - AUTHENTICATED
# ==========================================

@app.get("/api/chat")
def get_chat(current_user=Depends(get_current_user)):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("""
            SELECT * FROM chat_messages
            ORDER BY id DESC
            LIMIT 100
        """)

        return cur.fetchall()

    finally:
        cur.close()
        conn.close()


# ==========================================
# SEND CHAT MESSAGE - AUTHENTICATED
# ==========================================

@app.post("/api/chat")
def send_chat(
    chat: ChatCreate,
    current_user=Depends(get_current_user)
):

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    try:
        cur.execute("""
            INSERT INTO chat_messages (username, message)
            VALUES (%s, %s)
            RETURNING *
        """, (
            current_user["name"],
            chat.message
        ))

        result = cur.fetchone()
        conn.commit()

        return result

    finally:
        cur.close()
        conn.close()


# ==========================================
# PROJECT INFORMATION
# ==========================================

@app.get("/api/info")
def project_info():

    return {
        "project": "Krikbuzz Live",
        "version": "2.0.0",
        "description": "Live Cricket Match Centre with AI",
        "technology": [
            "Python",
            "FastAPI",
            "PostgreSQL",
            "JWT Authentication",
            "Argon2 Password Hashing",
            "Role Based Access Control",
            "Swagger UI"
        ],
        "roles": ["fan", "admin"],
        "status": "Running"
    }
@app.get("/login")
async def login_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"request": request}
    )
@app.get("/signup")
async def signup_page(request: Request):
    return templates.TemplateResponse(
    request=request,
    name="signup.html",
    context={"request": request}
)