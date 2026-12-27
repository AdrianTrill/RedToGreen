# Run RedToGreen on AWS

One small ARM server runs three containers: the app, PostgreSQL, and Caddy for HTTPS. [aws.yaml](aws.yaml) describes everything for CloudFormation, so you can also delete everything with one click.

**Costs.** About $35 a month in Frankfurt if it runs all the time: $28 for the server, $4 for the disk and $4 for the address. The model costs extra.

## Set it up

You need your own GitHub App. `uv run redtogreen create-app` creates one and saves its key.

1. **Secrets.** In the AWS console, open *Systems Manager > Parameter Store* and create three parameters of the type *SecureString*:

   | Name | Value |
   | --- | --- |
   | `/redtogreen/llm-api-key` | the key for your model |
   | `/redtogreen/github-webhook-secret` | `GITHUB_WEBHOOK_SECRET` from your `.env` |
   | `/redtogreen/github-private-key` | the contents of your `.pem` file |

2. **Server.** Open *CloudFormation > Create stack > With new resources*, upload `aws.yaml` and fill in the form. On the last page, confirm that it may create an IAM role.
3. **Webhooks.** When the stack is ready, copy `WebhookUrl` from its *Outputs* tab. Enter it on GitHub in your App's settings under *Webhook URL*.

The server needs about ten minutes for its first start. After that, the address in `Health` shows `{"status":"ok"}`.

## How it is protected

- **Few ways in.** Only the ports for HTTP and HTTPS are open. There is no SSH. If you need a terminal, select the server under *EC2 > Instances* and choose *Connect > Session Manager*.
- **Secrets** are encrypted in Parameter Store. They are not in the template.
- **Sandboxes** can't reach the server or its AWS identity. The app starts them through Docker, but they can't use Docker themselves.
- **What remains.** Whoever controls the app controls the server, because it can start containers. That's why the app itself never runs code from a repository. That only happens in sandboxes.

## Update or remove it

To update, run this in the terminal of the server:

```bash
sudo -i
cd /opt/redtogreen && git pull && docker compose --file deploy/compose.yaml up --detach --build
```

To remove everything, delete the stack in CloudFormation. The database is deleted with it.
