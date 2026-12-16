FROM public.ecr.aws/lambda/python:3.12

COPY packages/sanora-contracts /tmp/sanora-contracts
RUN python -m pip install \
        --no-cache-dir \
        --upgrade \
        --force-reinstall \
        --only-binary=:all: \
        /tmp/sanora-contracts \
        --target "${LAMBDA_TASK_ROOT}" \
    && PYTHONPATH="${LAMBDA_TASK_ROOT}" python -c \
        "from pydantic_core import ArgsKwargs; from sanora_contracts import NarrationRequest, strip_glosses" \
    && rm -rf /tmp/sanora-contracts

COPY deployment-stacks/lambdas/narration_worker/requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir -r /tmp/requirements.txt --target "${LAMBDA_TASK_ROOT}"

COPY deployment-stacks/lambdas/narration_worker/ ${LAMBDA_TASK_ROOT}/

CMD ["main.handler"]
