# Deployment guide

This page uses Render for the running services. To use Vercel instead, follow [DEPLOY_VERCEL.md](DEPLOY_VERCEL.md).

| Part | Host | File |
|---|---|---|
| PostgreSQL, FastAPI, Streamlit | Render | `render.yaml` |
| Status page | Vercel | `vercel-frontend/vercel.json` |
| Daily pipeline run | GitHub Actions | `.github/workflows/scheduled-run.yml` |

Order: GitHub, Render, Vercel, then connect them. Everything here fits the free plans.

## What the free plans mean for this project

Checked in the hosts' documentation in December 2026. Look again before you rely on it.

- **Render's free database expires 30 days after creation**, and is deleted 14 days later unless you upgrade. There are no backups. After that, create a new one: the API loads the sample data into an empty database by itself. ([Render: free plan](https://render.com/docs/free))
- **Free web services sleep** after 15 minutes without visitors and need about a minute to wake up. Open the links yourself shortly before an interview.
- **Files on a free web service are temporary.** Uploaded raw files are lost at a restart. Everything already loaded is safe in PostgreSQL. A file that was landed but not yet processed must be uploaded again, and the pipeline says so.
- **Background workers and cron jobs have no free plan on Render.** This project does not need a worker, because a run takes seconds. GitHub Actions starts the daily run.
- **Vercel is a poor fit for the Streamlit app.** Streamlit keeps a live connection to every visitor, and Vercel closes connections when a function reaches its time limit. In this guide Vercel serves a static page that reads the API.

## 1. GitHub

Push the project as described in the [README](../README.md#put-it-on-github). Open the **Actions** tab and wait for the green check of the CI workflow. Render deploys only after the checks pass.

## 2. Render

1. Sign in at <https://dashboard.render.com> with GitHub.
2. Choose **New**, then **Blueprint**, and select the repository. Render reads `render.yaml` and lists one database and two web services.
3. Render asks for the values that must not be in the repository:

   | Variable | Enter |
   |---|---|
   | `DASHBOARD_ADMIN_PASSWORD` | A password of your own. Without it, the public dashboard is read-only |
   | `CORS_ORIGINS` | `https://example.com` for now. You replace it in step 4 |
   | `REST_API_URL` (twice) | `https://example.com` for now. You replace it in step 4 |

4. Apply the Blueprint. The first build takes several minutes. The API creates the tables and loads the sample data before it starts.
5. Note both addresses, for example `https://ecommerce-pipeline-api.onrender.com`. Render adds letters if a name is taken.

Render creates `API_KEY` itself. You find it in the API service under **Environment**. `DATABASE_URL` is filled in from the database.

**Check:**

- `https://<api>/health/ready` answers `{"status":"ready","database":"ok"}`
- `https://<api>/docs` shows the documentation
- `https://<dashboard>/` shows figures

## 3. Vercel

1. Sign in at <https://vercel.com> with GitHub, choose **Add New**, then **Project**, and import the repository.
2. Set **Root Directory** to `vercel-frontend`. This matters: Vercel would otherwise find the Python code and try to deploy that. `vercel.json` sets the rest.
3. Add environment variables:

   | Variable | Value |
   |---|---|
   | `API_BASE_URL` | `https://<api>.onrender.com` |
   | `DASHBOARD_URL` | `https://<dashboard>.onrender.com` |
   | `GITHUB_URL` | `https://github.com/Manisha3009/end-to-end-data-pipeline` |

   These become part of the public page. Never put `API_KEY` here.
4. Deploy, and note the address, for example `https://end-to-end-data-pipeline.vercel.app`.

From now on, every push to `main` deploys both hosts, and pull requests get a preview on Vercel. Changing a variable in Vercel needs a redeploy, because the values are built into the page.

## 4. Connect the parts

In Render, under **Environment**:

- API service: set `CORS_ORIGINS` to your Vercel address, without a slash at the end.
- API **and** dashboard service: set `REST_API_URL` to `https://<api>.onrender.com/partner-demo/orders`.

Save. Both services restart. The status page on Vercel should now show figures.

## 5. Daily run

In the GitHub repository, open **Settings**, **Secrets and variables**, **Actions**, and add two secrets:

| Secret | Value |
|---|---|
| `API_URL` | `https://<api>.onrender.com` |
| `API_KEY` | The value from Render |

Test it: **Actions**, **Daily pipeline run**, **Run workflow**. It then runs every night at about 01:47 in India. GitHub pauses schedules in public repositories after 60 days without activity; one click turns them on again.

With a paid Render plan you can use the cron job prepared at the end of `render.yaml` instead.

## Problems and solutions

| Symptom | Cause and solution |
|---|---|
| Page loads for a minute | The free service was asleep. Wait, then reload |
| Status page: "could not be loaded" | `CORS_ORIGINS` does not match the Vercel address exactly, or the API is asleep. Look at the browser console |
| Status page: "not connected yet" | `API_BASE_URL` is missing in Vercel. Add it and redeploy |
| Run ends as `partial`, error mentions the API | `REST_API_URL` is wrong or still a placeholder. Correct it, or clear it to skip the source |
| `requires DATABASE_URL to point at PostgreSQL` | `DATABASE_URL` is missing on that service |
| Trigger answers 503 "API_KEY is not configured" | Set `API_KEY` on the API service |
| Render: "only one free database" | Delete the old free database or use its address in `DATABASE_URL` |
| Service stops with "out of memory" | Free services have 512 MB. The API used about 170 MB and the dashboard about 240 MB in local tests. Reduce `BATCH_SIZE` or the file size |

## Before you share the links

- [ ] `.env` is not on GitHub (`git ls-files .env` prints nothing)
- [ ] `APP_ENV` is `production` on both Render services
- [ ] `DASHBOARD_ADMIN_PASSWORD` is set and not used anywhere else
- [ ] `POST /api/v1/pipeline/runs` without a key answers 401
- [ ] The links are in the "About" section of the GitHub repository
