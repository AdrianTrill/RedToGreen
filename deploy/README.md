# Run RedToGreen on AWS

**You don't need this to use RedToGreen.** It also runs for free on a laptop, because it doesn't need a public address. That's why I haven't deployed it on AWS. I only tested the containers and the template on my computer.

One small server runs three containers: the app, PostgreSQL, and Caddy for HTTPS. [aws.yaml](aws.yaml) describes everything for CloudFormation, so you can also delete everything with one click.

**Costs.** Nothing with the [AWS Free plan](https://aws.amazon.com/free/), which new customers get for six months. It never charges you. Its credits last for about a month if the server runs all the time, and longer if you stop it in between. Without the Free plan, choose `t4g.medium`, which costs about $35 a month in Frankfurt.

**The model** has to be reachable from the internet. [NVIDIA](https://build.nvidia.com) offers several open models for free. Take one that can call tools.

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
