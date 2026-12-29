#!/bin/sh
# 서버를 처음 켤 때 한 번 돈다(cloud-init).
set -eu
export DEBIAN_FRONTEND=noninteractive

# 켜진 직후 고정 IP로 바뀌면서 받던 것이 끊길 수 있다.
retry() {
  for _ in 1 2 3 4 5; do
    "$@" && return
    sleep 15
  done
  return 1
}
retry apt-get update -q
retry apt-get install -yq docker.io docker-compose-v2 jq curl
retry snap install aws-cli --classic

# 메모리가 잠깐 넘칠 때 컨테이너가 죽지 않게 한다.
fallocate -l 2G /swapfile
chmod 600 /swapfile
mkswap /swapfile
swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab

# 죽은 프로세스의 메모리를 디스크에 남기지 않는다. 공시 전 파일이 들어 있을 수 있다.
systemctl disable --now apport.service || true
echo 'kernel.core_pattern=|/bin/false' > /etc/sysctl.d/99-tieout.conf
sysctl -q -p /etc/sysctl.d/99-tieout.conf

# 보안 업데이트는 우분투가 스스로 받는다. 재시작이 필요하면 새벽에 한다.
cat > /etc/apt/apt.conf.d/52tieout <<'EOF'
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "18:30";
EOF

install -d -m 700 /opt/tieout
