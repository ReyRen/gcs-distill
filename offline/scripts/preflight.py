#!/usr/bin/env python3
import argparse
import json
import os
import re
import subprocess
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument('--shared-root', type=Path, required=True)
images = p.add_mutually_exclusive_group()
images.add_argument('--data-only', action='store_true')
images.add_argument('--trainer-only', action='store_true', help='only check the student training image')
p.add_argument('--trainer-image', help='student training image tag configured on the platform')
accelerator = p.add_mutually_exclusive_group()
accelerator.add_argument('--gpu-device')
accelerator.add_argument('--npu-devices', help='comma-separated physical Ascend device IDs')
p.add_argument('--arch', choices=['amd64', 'arm64'], default='amd64')
p.add_argument('--model', type=Path)
p.add_argument('--container-network', help='optional existing worker network name or ID')
a = p.parse_args()
root = a.shared_root.resolve()
if not root.is_dir() or not os.path.ismount(str(root)):
    raise RuntimeError('shared storage root must already be mounted')
subprocess.check_call(['docker', 'info', '--format', '{{.OSType}}/{{.Architecture}}'])
if a.container_network:
    net = json.loads(subprocess.check_output(['docker', 'network', 'inspect', a.container_network]))[0]
    if net.get('Driver') == 'overlay' and not net.get('Attachable'):
        raise RuntimeError('worker overlay network must allow containers to attach')
if a.arch == 'arm64':
    data = 'gcs/distill-data:2.0.0-aeb8ca3-arm64'
    trainer = 'gcs/distill-trainer:0.9.3-cann9.1.1-torch2.10.0-hdk26.1.1-910c-vl-arm64'
    manifest_path = Path(__file__).resolve().parent.parent / 'manifest.json'
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            for item in manifest.get('images', []):
                if item.get('role') == 'data' and item.get('tag'):
                    data = item['tag']
                elif item.get('role') == 'trainer' and item.get('tag'):
                    trainer = item['tag']
        except Exception:
            pass
else:
    data = 'gcs/distill-data:2.0.0-aeb8ca3-x86_64'
    trainer = 'gcs/distill-trainer:0.9.3-cu124-vl-x86_64'
trainer = a.trainer_image or trainer
if (a.gpu_device and a.arch != 'amd64') or (a.npu_devices and a.arch != 'arm64'):
    p.error('accelerator selection must match the target architecture')
docker = ['docker', 'run', '--rm', '--pull=never', '--network', 'none']
cpu = docker + (['--runtime', 'runc'] if a.arch == 'arm64' else [])
tests = [] if a.trainer_only else [(data, ['easydistill', '--list-jobs'])]
if not a.data_only:
    if a.arch == 'arm64':
        tests.append((trainer, ['python3', '-c', 'from importlib.metadata import version; print(version("llamafactory"), version("torch-npu"))']))
    else:
        tests.append((trainer, ['llamafactory-cli', 'version']))
for image, command in tests:
    platform = subprocess.check_output(['docker', 'image', 'inspect', '--format', '{{.Os}}/{{.Architecture}}', image]).decode().strip()
    if platform != 'linux/' + a.arch:
        raise RuntimeError('target image platform mismatch: ' + image)
    subprocess.check_call(cpu + [image] + command)
if a.gpu_device:
    code = 'import torch; assert torch.cuda.is_available(); x=torch.ones(1,device="cuda"); print(torch.__version__,torch.version.cuda,x.item())'
    subprocess.check_call(docker + ['--gpus', 'device='+a.gpu_device, trainer, 'python', '-c', code])
if a.npu_devices:
    indices = a.npu_devices.split(',')
    if not all(x.isascii() and x.isdigit() for x in indices) or len(set(indices)) != len(indices):
        p.error('provide distinct numeric Ascend card IDs')
    # Atlas A3 / 910C uses dual-die packaging where physical/logic device IDs
    # may not match NPU card slot IDs. Resolve via `npu-smi info -m` when available.
    chip_map = {}
    try:
        mapping = subprocess.check_output(['npu-smi', 'info', '-m'], text=True)
        for line in mapping.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[0].isdigit() and parts[1].isdigit() and parts[2].isdigit():
                npu_id, chip_id, logic_id = parts[0], parts[1], parts[2]
                chip_name = ' '.join(parts[3:])
                chip_map[logic_id] = (npu_id, chip_id, chip_name)
                chip_map.setdefault(npu_id, (npu_id, chip_id, chip_name))
    except Exception:
        pass
    for index in indices:
        npu_id, chip_id, mapped_name = chip_map.get(index, (index, '0', ''))
        if re.search(r'(?:Ascend\s*)?(910B|910C|910_93)\w*\b', mapped_name, re.I):
            continue
        board = subprocess.check_output(['npu-smi', 'info', '-t', 'board', '-i', npu_id, '-c', chip_id], text=True)
        if not re.search(r'^\s*Chip Name\s*:\s*(?:Ascend\s*)?(910B|910C|910_93)\w*\b', board, re.M | re.I):
            raise RuntimeError('the ARM64 trainer requires Ascend 910B/910C, check card ' + index)
    code = f'''
import ctypes
import llamafactory
import qwen_vl_utils
import torch
import torch_npu

assert ctypes.CDLL("libopapi.so").aclnnMatmul
torch_npu.npu.set_compile_mode(jit_compile=False)
assert torch.npu.device_count() == {len(indices)}, "device count does not match the assigned cards"
for index in range({len(indices)}):
    torch.npu.set_device(index)
    x = torch.ones((1, 2, 8, 8), device=f"npu:{{index}}", dtype=torch.float16, requires_grad=True)
    loss = (x @ x).sum()
    loss.backward()
    assert loss.item() == 1024 and x.grad.sum().item() == 2048
    print("ASCEND_NPU_OK", index, torch.npu.get_device_name(index))
'''
    subprocess.check_call(docker + ['--runtime', 'ascend', '-e', 'ASCEND_VISIBLE_DEVICES='+a.npu_devices, trainer, 'python3', '-c', code])
if a.model:
    model = a.model.resolve()
    if root not in model.parents:
        raise RuntimeError('model must be under the shared root')
    code = 'from transformers import AutoConfig,AutoTokenizer; AutoConfig.from_pretrained("/model",local_files_only=True); AutoTokenizer.from_pretrained("/model",local_files_only=True); print("OFFLINE_MODEL_OK")'
    # The offline tokenizer check runs without host driver libraries on ARM.
    tokenizer_env = ['-e', 'USE_TORCH=0'] if a.arch == 'arm64' else []
    subprocess.check_call(cpu + tokenizer_env + ['-v', str(model)+':/model:ro', trainer, 'python3', '-c', code])
print('PREFLIGHT_OK; verify cross-node shared mounts and teacher reachability separately')
