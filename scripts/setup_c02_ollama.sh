#!/usr/bin/env bash
# setup_c02_ollama.sh — Install Ollama + qwen2.5:7b on C02 (62.171.177.189)
# Run from DIXTER: bash setup_c02_ollama.sh
# C02: 4-core AMD EPYC, 7.8 GB RAM, 4 GB swap already present, Docker installed
set -euo pipefail

C02="rla@62.171.177.189"
SSH="ssh -i ~/.ssh/id_ed25519 $C02"

echo "=== C02 Setup: Ollama + qwen2.5:7b ==="
echo "Target: 62.171.177.189"
echo ""

# 1. Install Ollama
echo "Step 1/5: Installing Ollama..."
$SSH "curl -fsSL https://ollama.com/install.sh | sh"
echo "✅ Ollama installed"

# 2. Configure Ollama to listen on all interfaces (needed for Orchestrator SSH dispatch)
echo "Step 2/5: Configuring Ollama to listen on 0.0.0.0..."
$SSH "sudo mkdir -p /etc/systemd/system/ollama.service.d/ && \
  sudo tee /etc/systemd/system/ollama.service.d/listen.conf << 'EOF'
[Service]
Environment=\"OLLAMA_HOST=0.0.0.0:11434\"
EOF
sudo systemctl daemon-reload && sudo systemctl restart ollama && sleep 3"
echo "✅ Ollama configured on 0.0.0.0:11434"

# 3. Pull qwen2.5:7b (4.7 GB — fits entirely in RAM, no swap needed)
echo "Step 3/5: Pulling qwen2.5:7b (4.7 GB, ~2-3 min)..."
$SSH "ollama pull qwen2.5:7b"
echo "✅ qwen2.5:7b pulled"

# 4. Warm-up test
echo "Step 4/5: Warm-up test (first call = cold start ~46s)..."
$SSH 'curl -s http://localhost:11434/api/generate \
  -d "{\"model\":\"qwen2.5:7b\",\"prompt\":\"reply with just: ok\",\"stream\":false}" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); print(\"Response:\", d[\"response\"][:30], \"| Time:\", round(d[\"total_duration\"]/1e9,1), \"s\")"'
echo "✅ Warm-up OK"

# 5. Clone CFD research scripts
echo "Step 5/5: Installing CFD sweep script..."
$SSH "mkdir -p ~/cfd/scripts && \
  curl -fsSL https://raw.githubusercontent.com/Dixter999/cfd/main/k8s/cronjobs/run_cfd_sweep.sh \
    -o ~/cfd/scripts/run_cfd_sweep.sh 2>/dev/null || \
  echo 'Note: run_cfd_sweep.sh not yet in repo — will be deployed via Orchestrator'"

# Final check
echo ""
echo "=== C02 Status Check ==="
$SSH "ollama list && echo '' && free -h | grep Mem && df -h / | tail -1"
echo ""
echo "✅ C02 ready for Phase 2"
echo ""
echo "Verify from k8s server:"
echo "  ssh rla@10.0.0.5 'curl -s http://10.204.201.X:11434/api/tags'"
echo "  (replace X with C02's WireGuard IP: 10.204.201.21)"
