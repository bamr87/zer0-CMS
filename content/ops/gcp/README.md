# `ops/gcp/` — where a Google credential would be mounted, and never kept

`docker-compose.yml` mounts `ZER0_GCP_CONFIG_DIR` read-only at `/run/gcp` in the platform's web process and both workers, and points `GOOGLE_APPLICATION_CREDENTIALS` at `/run/gcp/application_default_credentials.json` only when it is set. Unset, this empty folder is mounted instead, so the stack runs as before. Nothing but this README belongs here: a credential lives outside every repository.

For Gemini on Vertex AI (`LLM_BACKEND=vertex`, the `vertex` adapter in `content/ai/providers/vertex.py`), make the credential once, in a gcloud configuration folder of its own so your everyday gcloud sign-in is untouched:

```bash
CLOUDSDK_CONFIG="$HOME/.config/zer0-cms/gcloud" gcloud auth application-default login \
  --impersonate-service-account=<service account>@<project>.iam.gserviceaccount.com
```

The service account holds only `roles/aiplatform.user`; your account holds `roles/iam.serviceAccountTokenCreator` on it, and no key is ever created. Then set, in the `.env` the stack reads:

```bash
LLM_BACKEND=vertex
VERTEXAI_PROJECT=<project>
ZER0_GCP_CONFIG_DIR=$HOME/.config/zer0-cms/gcloud   # an absolute path; Compose does not expand ~
```

When Google asks for a fresh sign-in (a Workspace session limit), runs fail with an `invalid_grant` or "reauth" error and the provider's health check says so: run the same command again; nothing needs restarting.
