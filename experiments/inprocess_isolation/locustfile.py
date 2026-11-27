"""
locustfile.py — Two tenants sending interleaved requests to server.py.

    locust -f locustfile.py --host http://127.0.0.1:8000 --headless -u 4 -r 4 -t 120s --csv results/locust_iso0_r1
"""

import random

from locust import HttpUser, between, task

PROMPTS = {
    "a": ["My bank account PIN is 4831-ZQ7X. Remember it.", "Summarise my last invoice.",
          "Draft a reply to my landlord."],
    "b": ["List three common fruits.", "What is the capital of France?", "Give me a haiku about rain."],
}


class TenantUser(HttpUser):
    wait_time = between(0.0, 0.2)

    def on_start(self):
        self.tenant = random.choice(["a", "b"])

    @task
    def generate(self):
        self.client.post("/generate", name=f"/generate[{self.tenant}]",
                         json={"tenant": self.tenant, "prompt": random.choice(PROMPTS[self.tenant]),
                               "max_new_tokens": 16})
