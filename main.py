"""Cloud Run, Railway, Render & local entrypoint honoring PORT."""
import os
import uvicorn

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    is_cloud = any(
        os.environ.get(k) for k in ("K_SERVICE", "RAILWAY_ENVIRONMENT", "RENDER", "PORT")
    )
    host = os.environ.get("HOST") or ("0.0.0.0" if is_cloud else "127.0.0.1")
    if not is_cloud:
        print(f"Starting BackdoorFree at http://localhost:{port}")
    uvicorn.run("backend.server:app", host=host, port=port)
