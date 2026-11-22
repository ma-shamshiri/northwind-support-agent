import { execFileSync } from "node:child_process";
import path from "node:path";

/**
 * Where the end-to-end test runs: the local servers (default; Playwright starts any
 * that are not running), or the local Kubernetes cluster with E2E_TARGET=cluster
 * (deploy/k8s: already deployed, reached through its ingress).
 */
export const CLUSTER = process.env.E2E_TARGET === "cluster";
export const API = CLUSTER ? "http://api.northwind.localhost:8080" : "http://127.0.0.1:8000";
export const APP = CLUSTER ? "http://app.northwind.localhost:8080" : "http://localhost:3000";

const REPO = path.join(__dirname, "..", "..");

/** Creates the test's operator, or gives it a new password, where the API's database is. */
export function createOperator(email: string, password: string): void {
  if (!CLUSTER) {
    execFileSync("uv", ["run", "northwind-api", "create-operator", "--replace-password"], {
      cwd: REPO,
      env: { ...process.env, OPERATOR_EMAIL: email, OPERATOR_PASSWORD: password },
      stdio: ["ignore", "ignore", "inherit"],
    });
    return;
  }
  // In an API pod, which has the database settings. The password goes over standard
  // input, never on a command line, where the laptop's process list would show it.
  const script =
    'read -r OPERATOR_PASSWORD && export OPERATOR_PASSWORD && OPERATOR_EMAIL="$1" ' +
    "exec northwind-api create-operator --replace-password";
  execFileSync(
    "kubectl",
    ["--namespace=northwind", "exec", "--stdin", "deploy/api", "--", "sh", "-c", script, "sh", email],
    { input: `${password}\n`, stdio: ["pipe", "ignore", "inherit"] },
  );
}
