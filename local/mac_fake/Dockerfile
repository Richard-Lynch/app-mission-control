# syntax=docker/dockerfile:1
# The end-to-end test's invented Mac (local/compose.e2e.yaml, `mac-fake`): the production image for
# its Python, an sshd, and the four tools the probe runs, each printing invented numbers. Never
# part of the local run.
ARG API_IMAGE=api
FROM ${API_IMAGE}
USER 0:0
RUN apt-get update \
    && apt-get install --yes --no-install-recommends openssh-server \
    && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_*
# The app's user, with a shell and a home: the sshd runs as it, and so lets in nobody else.
RUN usermod --shell /bin/sh --home /home/app app \
    && install --directory --mode 700 --owner 10001 --group 10001 /home/app /home/app/.ssh /keys \
    && ln -s "$(readlink -f "$(command -v python3)")" /usr/bin/python3
COPY sshd_config start.sh /mac/
COPY --chmod=755 top vm_stat /usr/bin/
COPY --chmod=755 sysctl /usr/sbin/
COPY --chmod=755 ccs /usr/local/bin/
USER 10001:10001
HEALTHCHECK NONE
CMD ["sh", "/mac/start.sh"]
