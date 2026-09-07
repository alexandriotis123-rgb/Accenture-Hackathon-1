run command on terminal:

uv run uvicorn hackathon_agent.main:app --reload

while this command still runs on one terminal,open another one and type:

Invoke-RestMethod `
  -Uri http://127.0.0.1:8000/chat `
  -Method Post `
  -ContentType "application/json" `
  -Body '{"message":"What is an AI agent? Answer in one sentence."}'

  if this answers,you are good


next step.Stop the run on the first terminal.then type:

docker compose up --build

