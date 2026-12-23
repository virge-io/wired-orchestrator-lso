FROM python:3.13.13-alpine

# Keep in sync with lso/lso.env
ENV ANSIBLE_COLLECTIONS_PATH=/app/demo/ansible/ansible_collections

WORKDIR /app

RUN apk add --update --no-cache gcc libc-dev libffi-dev

RUN pip install orchestrator-lso=="5.0.1" ansible-core=="2.21.3"

RUN pip install pynetbox ansible

# Needed by juniper.device
RUN pip install junos-eznc jxmlease xmltodict

# From version 50 it prints a deprecation warning when Ansible starts, and LSO 5.0.1 then rejects every inventory
RUN pip install "cryptography<50"

RUN mkdir -p $ANSIBLE_COLLECTIONS_PATH

RUN ansible-galaxy collection install nokia.srlinux juniper.device:==2.0.9

EXPOSE 8000
ENTRYPOINT []
CMD ["python", "-m",  "uvicorn", "lso.app:app", "--host", "0.0.0.0", "--port", "8000"]
