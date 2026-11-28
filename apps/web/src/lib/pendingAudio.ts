import type { AsrDraftResult, RecordingResult } from '../types';

const STORE = 'recordings';
const DRAFTS = 'drafts';
const RETENTION_MS = 7 * 24 * 60 * 60 * 1000;

interface PendingAudio {
  attemptId: string;
  blob: Blob;
  expiresAt: number;
}

export interface SavedAsrDraft {
  recording: Omit<RecordingResult, 'url'>;
  draft: AsrDraftResult;
  transcript: string;
}

type StoredAsrDraft = SavedAsrDraft & { scope: string; expiresAt: number };
let draftQueue: Promise<void> = Promise.resolve();

function openQueue(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('retest-pending-audio', 2);
    request.onupgradeneeded = () => {
      for (const [name, keyPath] of [[STORE, 'attemptId'], [DRAFTS, 'scope']]) {
        if (!request.result.objectStoreNames.contains(name)) {
          const store = request.result.createObjectStore(name, { keyPath });
          store.createIndex('expiresAt', 'expiresAt');
        }
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function updateQueue<T>(
  action: (store: IDBObjectStore, now: number) => IDBRequest<T>, storeName = STORE,
): Promise<T> {
  const db = await openQueue();
  try {
    return await new Promise((resolve, reject) => {
      const transaction = db.transaction(storeName, 'readwrite');
      const store = transaction.objectStore(storeName);
      const now = Date.now();
      const expired = store.index('expiresAt').openKeyCursor(IDBKeyRange.upperBound(now));
      let request: IDBRequest<T>;
      expired.onsuccess = () => {
        const cursor = expired.result;
        if (cursor) {
          store.delete(cursor.primaryKey);
          cursor.continue();
        } else {
          request = action(store, now);
        }
      };
      transaction.oncomplete = () => resolve(request.result);
      transaction.onabort = () => reject(transaction.error ?? new Error('录音存储事务已取消'));
    });
  } finally {
    db.close();
  }
}

export async function readPendingAudio(attemptId: string): Promise<Blob | null> {
  const entry: PendingAudio | undefined = await updateQueue(store => store.get(attemptId));
  return entry && entry.expiresAt > Date.now() ? entry.blob : null;
}

export async function rememberPendingAudio(attemptId: string, blob: Blob): Promise<void> {
  await updateQueue((store, now) => store.put({ attemptId, blob, expiresAt: now + RETENTION_MS }));
}

export async function forgetPendingAudio(attemptId: string): Promise<void> {
  await updateQueue(store => store.delete(attemptId));
}

function draftAction<T>(action: (store: IDBObjectStore, now: number) => IDBRequest<T>): Promise<T> {
  const result = draftQueue.then(() => updateQueue(action, DRAFTS));
  draftQueue = result.then(() => undefined, () => undefined);
  return result;
}

export async function readAsrDraft(scope: string): Promise<SavedAsrDraft | null> {
  const entry: StoredAsrDraft | undefined = await draftAction(store => store.get(scope));
  return entry && entry.expiresAt > Date.now() ? entry : null;
}

export async function rememberAsrDraft(scope: string, snapshot: SavedAsrDraft): Promise<void> {
  await draftAction((store, now) => store.put({ ...snapshot, scope, expiresAt: now + RETENTION_MS }));
}

export async function forgetAsrDraft(scope: string): Promise<void> {
  await draftAction(store => store.delete(scope));
}
