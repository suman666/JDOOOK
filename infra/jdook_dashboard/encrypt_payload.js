// 面板数据加密：PBKDF2-SHA256 + AES-256-GCM，密文格式与前端 noble 解密库一致。
const fs = require('fs');
const crypto = require('crypto');

const input = process.argv[2];
const output = process.argv[3];
const password = process.env.JDOOK_DASH_PASSWORD || '';
if (!input || !output || !password) {
  console.error('用法: JDOOK_DASH_PASSWORD=... node encrypt_payload.js <input.json> <output.json>');
  process.exit(2);
}

const iterations = 120000;
const salt = crypto.randomBytes(16);
const iv = crypto.randomBytes(12);
const key = crypto.pbkdf2Sync(password, salt, iterations, 32, 'sha256');
const cipher = crypto.createCipheriv('aes-256-gcm', key, iv);
const ciphertext = Buffer.concat([cipher.update(fs.readFileSync(input)), cipher.final()]);
const tag = cipher.getAuthTag();
const out = {
  format: 'jdook-dashboard-v1',
  encrypted: true,
  kdf: 'PBKDF2-SHA256',
  iterations,
  salt: salt.toString('base64'),
  iv: iv.toString('base64'),
  ciphertext: Buffer.concat([ciphertext, tag]).toString('base64'),
};
fs.writeFileSync(output, JSON.stringify(out));
