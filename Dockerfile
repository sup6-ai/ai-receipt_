# ==============================================================================
# File: Dockerfile
# What this file does in our project:
#   Defines the multi-stage Docker image build for the AI Receipt application,
#   combining the compiled React/Vite frontend dashboard and the FastAPI Python
#   backend (including local CPU ML dependencies) into one runnable container.
# What it is responsible for:
#   Stage 1 (`ui`): Installs Node dependencies and builds the production static
#                   frontend bundle (`dist/`).
#   Stage 2 (runtime): Installs Python backend, CPU-only PyTorch, and router/NLP
#                      packages, copies backend code and built frontend static
#                      files, exposes port 8000, and launches Uvicorn.
# ==============================================================================

# Stage 1: Use lightweight Node.js 22 on Alpine Linux as a build-only stage named `ui` to compile the frontend.
FROM node:22-alpine AS ui
# Set `/ui` as the working directory inside the frontend build container.
WORKDIR /ui
# Copy only `package.json` and `package-lock.json` first so Docker caches `npm ci` unless dependencies change.
COPY frontend/package.json frontend/package-lock.json ./
# Perform a clean, deterministic install of frontend packages without audit or funding noise.
RUN npm ci --no-audit --no-fund
# Copy the remaining frontend source files (JSX, CSS, Vite config, index.html) into `/ui`.
COPY frontend/ .
# Build the optimized production static bundle into `/ui/dist/`.
RUN npm run build
# Stage 2: Start the final runtime image from slim Python 3.12 (smaller footprint than full Debian Python).
FROM python:3.12-slim
# Set `/app` as the working directory for the FastAPI backend and model provisioning scripts.
WORKDIR /app
# Copy backend and ML router requirement manifests first to leverage Docker layer caching on pip installs.
COPY backend/requirements.txt backend/requirements-router.txt ./
# Install core API/DB packages, CPU-only PyTorch (avoids multi-GB CUDA libraries), and HuggingFace router/embedding packages without pip cache.
RUN pip install --no-cache-dir -r requirements.txt && pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu 'torch>=2.6,<3' && pip install --no-cache-dir -r requirements-router.txt
# Copy all backend Python source files, downloads, and provisioning scripts into `/app`.
COPY backend/ .
# Copy the compiled frontend bundle from Stage 1 into `/app/static/` so FastAPI serves the dashboard directly.
COPY --from=ui /ui/dist/ ./static/
# Document that the container listens for HTTP traffic on port 8000.
EXPOSE 8000
# Start the FastAPI ASGI application via Uvicorn, binding to all container interfaces on port 8000.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
