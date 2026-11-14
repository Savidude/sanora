FROM public.ecr.aws/lambda/python:3.12

COPY deployment-stacks/lambdas/server/requirements.txt .
RUN python -m pip install -r requirements.txt -t /var/task

COPY deployment-stacks/lambdas/server/ /var/task
COPY packages/sanora-contracts/src/sanora_contracts /var/task/sanora_contracts

CMD ["main.handler"]