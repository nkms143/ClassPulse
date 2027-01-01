/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_WHATSAPP_AUTOMATION_UI?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
