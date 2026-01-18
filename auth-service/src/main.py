from fastapi import FastAPI, Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr, validator
from datetime import datetime, timedelta
from typing import Optional
import asyncpg
import os
import redis
from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST, Counter, Histogram
import time

app = FastAPI(
    title="Auth Service - Fitness Club",
    description="Микросервис для аутентификации и управления клиентами",
    version="1.0.0"
)

# Создаем метрики
REQUEST_COUNT = Counter(
    'fastapi_requests_total',
    'Total HTTP Requests',
    ['method', 'endpoint', 'status_code']
)

REQUEST_LATENCY = Histogram(
    'fastapi_request_duration_seconds',
    'HTTP request duration in seconds',
    ['method', 'endpoint']
)

# Настройка CORS с более широкими настройками
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Для разработки разрешаем все origins
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["*"],
    expose_headers=["*"],
    max_age=3600,
)

# Middleware для метрик
@app.middleware("http")
async def add_prometheus_middleware(request: Request, call_next):
    start_time = time.time()
    response = await call_next(request)
    process_time = time.time() - start_time
    
    REQUEST_COUNT.labels(
        method=request.method,
        endpoint=request.url.path,
        status_code=response.status_code
    ).inc()
    
    REQUEST_LATENCY.labels(
        method=request.method,
        endpoint=request.url.path
    ).observe(process_time)
    
    return response

# Эндпоинт для метрик
@app.get("/metrics")
async def metrics():
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST
    )


# Добавьте обработчик OPTIONS для всех путей
@app.options("/{path:path}")
async def options_handler(path: str):
    return JSONResponse(
        status_code=200,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "*",
        }
    )


# Конфигурация
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://fitness_admin:fitness_secret@postgres:5432/fitness_admin")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
SECRET_KEY = os.getenv("JWT_SECRET", "development_secret_key_change_in_production")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30

redis_client = redis.from_url(REDIS_URL)
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")

# Модели данных
class ClientRegister(BaseModel):
    full_name: str
    phone: str
    email: EmailStr
    password: str
    
    @validator('phone')
    def validate_phone(cls, v):
        phone_pattern = r'^\+7\d{10}$|^8\d{10}$'
        if not re.match(phone_pattern, v.replace(" ", "")):
            raise ValueError('Phone must be in format +7XXXXXXXXXX or 8XXXXXXXXXX')
        return v
    
    @validator('password')
    def validate_password(cls, v):
        if len(v) < 6:
            raise ValueError('Password must be at least 6 characters')
        return v

class ChangePassword(BaseModel):
    old_password: str
    new_password: str
    
    @validator('new_password')
    def validate_password(cls, v):
        if len(v) < 6:
            raise ValueError('Password must be at least 6 characters')
        return v

class ClientLogin(BaseModel):
    email: EmailStr
    password: str

class ClientResponse(BaseModel):
    id: int
    full_name: str
    phone: str
    email: str
    is_active: bool
    created_at: datetime

class Token(BaseModel):
    access_token: str
    token_type: str
    expires_in: int
    client: ClientResponse

class ClientUpdate(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[EmailStr] = None

# Подключение к БД
@app.on_event("startup")
async def startup():
    app.state.pool = await asyncpg.create_pool(DATABASE_URL)

@app.on_event("shutdown")
async def shutdown():
    await app.state.pool.close()

# Вспомогательные функции
def verify_password(plain_password, hashed_password):
    try:
        # Обрезаем пароль если он слишком длинный (bcrypt ограничение 72 байта)
        if len(plain_password) > 72:
            plain_password = plain_password[:72]
            print(f"Пароль обрезан до 72 байт")
        
        # Проверяем, является ли hashed_password валидным bcrypt хэшем
        if hashed_password.startswith('$2a$') or hashed_password.startswith('$2b$') or hashed_password.startswith('$2y$'):
            return pwd_context.verify(plain_password, hashed_password)
        else:
            # Для старых некорректных хэшей из init.sql
            print(f"Некорректный формат хэша: {hashed_password[:20]}...")
            return False
            
    except Exception as e:
        print(f"Ошибка при проверке пароля: {e}")
        return False

def get_password_hash(password):
    return pwd_context.hash(password)

def create_access_token(data: dict, expires_delta: timedelta = None):
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire, "type": "client"})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt

async def authenticate_client(email: str, password: str):
    async with app.state.pool.acquire() as conn:
        client = await conn.fetchrow(
            "SELECT * FROM clients.clients WHERE email = $1 AND is_active = TRUE", 
            email
        )
        
        if not client:
            return False
        if not verify_password(password, client['password_hash']):
            return False
        return client

async def get_current_client(token: str = Depends(oauth2_scheme)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        client_id: str = payload.get("sub")
        token_type: str = payload.get("type")
        
        if client_id is None or token_type != "client":
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    
    cache_key = f"client:{client_id}"
    cached_client = redis_client.get(cache_key)
    
    if cached_client:
        return ClientResponse.parse_raw(cached_client)
    
    async with app.state.pool.acquire() as conn:
        client = await conn.fetchrow("""
            SELECT id, full_name, phone, email, is_active, created_at 
            FROM clients.clients 
            WHERE id = $1 AND is_active = TRUE
        """, int(client_id))
        
        if client is None:
            raise credentials_exception
        
        client_response = ClientResponse(**dict(client))
        redis_client.setex(cache_key, 300, client_response.json())
        return client_response

@app.post("/register", 
          response_model=ClientResponse,
          status_code=status.HTTP_201_CREATED,
          summary="Регистрация нового клиента",
          description="Создание учетной записи клиента фитнес-клуба")
async def register(client_data: ClientRegister):
    async with app.state.pool.acquire() as conn:
        try:
            hashed_password = get_password_hash(client_data.password)
            
            query = """
                INSERT INTO clients.clients 
                (full_name, phone, email, password_hash)
                VALUES ($1, $2, $3, $4)
                RETURNING id, full_name, phone, email, is_active, created_at
            """
            
            result = await conn.fetchrow(
                query,
                client_data.full_name,
                client_data.phone,
                client_data.email,
                hashed_password
            )
            
            # Очищаем возможный кеш
            redis_client.delete("clients:all")
            
            return ClientResponse(**dict(result))
            
        except asyncpg.exceptions.UniqueViolationError as e:
            if "email" in str(e):
                raise HTTPException(status_code=400, detail="Email уже зарегистрирован")
            elif "phone" in str(e):
                raise HTTPException(status_code=400, detail="Номер телефона уже зарегистрирован")
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

@app.post("/login", 
          response_model=Token,
          summary="Вход в систему",
          description="Аутентификация клиента по email и паролю")
async def login(login_data: ClientLogin):
    client = await authenticate_client(login_data.email, login_data.password)
    if not client:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный email или пароль",
        )
    
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": str(client['id'])}, 
        expires_delta=access_token_expires
    )
    
    client_response = ClientResponse(
        id=client['id'],
        full_name=client['full_name'],
        phone=client['phone'],
        email=client['email'],
        is_active=client['is_active'],
        created_at=client['created_at']
    )
    
    # Сохраняем сессию
    cache_key = f"session:{client['id']}:{access_token}"
    redis_client.setex(cache_key, access_token_expires.seconds, "active")
    
    return Token(
        access_token=access_token,
        token_type="bearer",
        expires_in=access_token_expires.seconds,
        client=client_response
    )

@app.post("/me/change-password",
         summary="Смена пароля",
         description="Изменение пароля текущего пользователя")
async def change_password(
    password_data: ChangePassword,
    current_client: ClientResponse = Depends(get_current_client)
):
    async with app.state.pool.acquire() as conn:
        # Получаем текущий хэш пароля
        client = await conn.fetchrow(
            "SELECT password_hash FROM clients.clients WHERE id = $1",
            current_client.id
        )
        
        if not client:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        
        # Проверяем старый пароль
        if not verify_password(password_data.old_password, client['password_hash']):
            raise HTTPException(status_code=400, detail="Неверный текущий пароль")
        
        # Хэшируем новый пароль
        new_password_hash = get_password_hash(password_data.new_password)
        
        # Обновляем пароль
        await conn.execute("""
            UPDATE clients.clients 
            SET password_hash = $1, updated_at = CURRENT_TIMESTAMP
            WHERE id = $2
        """, new_password_hash, current_client.id)
        
        # Очищаем кеш
        redis_client.delete(f"client:{current_client.id}")
        
        return {"message": "Пароль успешно изменен"}

@app.get("/me", 
         response_model=ClientResponse,
         summary="Получить текущего клиента",
         description="Возвращает информацию о текущем авторизованном клиенте")
async def read_clients_me(current_client: ClientResponse = Depends(get_current_client)):
    return current_client

@app.put("/me/update",
         response_model=ClientResponse,
         summary="Обновить данные клиента",
         description="Обновление информации профиля клиента")
async def update_client(
    update_data: ClientUpdate,
    current_client: ClientResponse = Depends(get_current_client)
):
    async with app.state.pool.acquire() as conn:
        update_fields = {}
        
        if update_data.full_name:
            update_fields['full_name'] = update_data.full_name
        if update_data.phone:
            update_fields['phone'] = update_data.phone
        if update_data.email:
            update_fields['email'] = update_data.email
        
        if not update_fields:
            raise HTTPException(status_code=400, detail="Нет данных для обновления")
        
        set_clause = ", ".join([f"{k} = ${i+2}" for i, k in enumerate(update_fields.keys())])
        query = f"""
            UPDATE clients.clients 
            SET {set_clause}, updated_at = CURRENT_TIMESTAMP
            WHERE id = $1
            RETURNING id, full_name, phone, email, is_active, created_at
        """
        
        try:
            result = await conn.fetchrow(
                query,
                current_client.id,
                *update_fields.values()
            )
            
            # Очищаем кеш
            redis_client.delete(f"client:{current_client.id}")
            
            return ClientResponse(**dict(result))
            
        except asyncpg.exceptions.UniqueViolationError:
            raise HTTPException(status_code=400, detail="Email или телефон уже используются")

@app.get("/health",
         summary="Проверка здоровья сервиса",
         description="Проверка доступности сервиса и подключения к БД")
async def health_check():
    try:
        async with app.state.pool.acquire() as conn:
            await conn.execute("SELECT 1")
        
        redis_client.ping()
        
        return {
            "status": "healthy",
            "database": "connected",
            "redis": "connected",
            "timestamp": datetime.utcnow().isoformat()
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Service unhealthy: {str(e)}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
