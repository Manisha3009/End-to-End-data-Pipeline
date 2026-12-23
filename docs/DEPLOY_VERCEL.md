# Deploy with Vercel (no Render)

| Part | Host |
|---|---|
| FastAPI | Vercel, project 1 (repository root) |
| PostgreSQL | Neon, created from inside Vercel |
| Status page | Vercel, project 2 (`vercel-frontend`) |
| Streamlit dashboard | Streamlit Community Cloud |

The dashboard is not on Vercel because Streamlit keeps a live connection open, and Vercel closes connections when a function reaches its time limit. ([Vercel: FastAPI and WebSockets](https://vercel.com/docs/frameworks/backend/fastapi))

The files used here are `vercel.json` and the `[tool.vercel]` and `dependencies` parts of `pyproject.toml`. `render.yaml` is simply ignored.

## 1. GitHub

Push the project as described in the [README](../README.md#put-it-on-github).

## 2. The API on Vercel

1. At <https://vercel.com> choose **Add New**, **Project**, and import the repository.
2. Leave **Root Directory** as the repository root. Name the project, for example `pipeline-api`.
3. Add these environment variables:

   | Name | Value |
   |---|---|
   | `APP_ENV` | `production` |
   | `API_KEY` | A long random text that you make: `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
   | `MAX_UPLOAD_MB` | `4` (Vercel limits the size of a request) |

4. Deploy. The address does not work yet, because there is no database.
5. In the project open **Storage**, create a **Neon** Postgres database on the free plan in the **Singapore** region, and connect it to this project. Vercel adds `DATABASE_URL` by itself.
6. **Deployments**, then **Redeploy**.

Check: `https://<api>/health/ready` answers `{"status":"ready","database":"ok"}`.

## 3. Load the sample data, once, from your computer

Copy the database connection string from the Storage page. In PowerShell, in the project folder:

```powershell
$env:DATABASE_URL = "<paste the connection string>"
python scripts/setup_demo.py
Remove-Item Env:DATABASE_URL
```

Then in the API project add `REST_API_URL` = `https://<api>/partner-demo/orders` and redeploy.

## 4. The dashboard on Streamlit Community Cloud

1. At <https://share.streamlit.io> sign in with GitHub and choose **Create app**.
2. Pick the repository, branch `main`, main file `app/main.py`.
3. Under **Advanced settings** choose Python 3.13 and paste into **Secrets**:

   ```toml
   APP_ENV = "production"
   DATABASE_URL = "<connection string>"
   DASHBOARD_ADMIN_PASSWORD = "<a password of your own>"
   REST_API_URL = "https://<api>/partner-demo/orders"
   ```

4. Deploy and note the address.

## 5. The status page on Vercel

1. **Add New**, **Project**, import the same repository again.
2. Set **Root Directory** to `vercel-frontend`.
3. Add `API_BASE_URL` (the API address), `DASHBOARD_URL` and `GITHUB_URL`. Never add `API_KEY` here.
4. Deploy. Then in the **API** project add `CORS_ORIGINS` = the status page address, without a slash at the end, and redeploy the API.

## 6. Daily run (optional)

In GitHub add the Actions secrets `API_URL` and `API_KEY`.

## Limits on Vercel

- A pipeline run started through the API finishes before the answer is sent, and must take less than 300 seconds. The sample data takes a few seconds.
- Only `/tmp` can be written, and it is temporary. An uploaded file that was not processed yet can disappear; the run then says to upload it again.
- File logs are temporary too. Read logs in the Vercel dashboard. The pipeline logs shown by the dashboard are in the database and stay.
- Free plans change. Check the current limits on each host.
