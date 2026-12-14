/**
 * What is put in, as files and folders with their structure (TRANS-3 AC-2, EC-5): from a drop (the browser's file
 * system entries, empty folders included) or from the folder picker (`webkitRelativePath`, which knows no empty
 * folders).
 */

export type Tree = { name: string; folders: Tree[]; files: File[] }

/** All files of a tree, at any depth. */
export function filesOf(tree: Tree): File[] {
  return [...tree.files, ...tree.folders.flatMap(filesOf)]
}

/** The files a folder picker gave, as the trees of their top folders. */
export function treesFromPicker(files: File[]): Tree[] {
  const tops: Tree[] = []
  for (const file of files) {
    const parts = (file.webkitRelativePath || file.name).split('/').filter(Boolean)
    if (parts.length < 2) continue
    let level = tops
    let node: Tree | undefined
    for (const part of parts.slice(0, -1)) {
      node = level.find((tree) => tree.name === part)
      if (!node) {
        node = { name: part, folders: [], files: [] }
        level.push(node)
      }
      level = node.folders
    }
    node!.files.push(file)
  }
  return tops
}

type Entry = FileSystemEntry
type DirectoryEntry = FileSystemDirectoryEntry
type FileEntry = FileSystemFileEntry

function readAll(directory: DirectoryEntry): Promise<Entry[]> {
  const reader = directory.createReader()
  const found: Entry[] = []
  return new Promise((resolve, reject) => {
    // `readEntries` gives a batch at a time (100 in Chrome) until an empty one.
    const next = () =>
      reader.readEntries((batch) => {
        if (batch.length === 0) return resolve(found)
        found.push(...batch)
        next()
      }, reject)
    next()
  })
}

function fileOf(entry: FileEntry): Promise<File> {
  return new Promise((resolve, reject) => entry.file(resolve, reject))
}

async function treeOf(directory: DirectoryEntry): Promise<Tree> {
  const tree: Tree = { name: directory.name, folders: [], files: [] }
  for (const entry of await readAll(directory)) {
    if (entry.isDirectory) tree.folders.push(await treeOf(entry as DirectoryEntry))
    else if (entry.isFile) tree.files.push(await fileOf(entry as FileEntry))
  }
  return tree
}

/** What was dropped: loose files and folders with everything in them. */
export async function fromDrop(transfer: DataTransfer): Promise<{ files: File[]; trees: Tree[] }> {
  const entries = [...transfer.items]
    .filter((item) => item.kind === 'file')
    .map((item) => (typeof item.webkitGetAsEntry === 'function' ? item.webkitGetAsEntry() : null))
  if (entries.length === 0 || entries.some((entry) => entry === null)) {
    // No entries to walk (an old browser): the files as they are.
    return { files: [...transfer.files], trees: [] }
  }
  const files: File[] = []
  const trees: Tree[] = []
  for (const entry of entries as Entry[]) {
    if (entry.isDirectory) trees.push(await treeOf(entry as DirectoryEntry))
    else if (entry.isFile) files.push(await fileOf(entry as FileEntry))
  }
  return { files, trees }
}

/** While something is dragged over the page: how many files and folders. The browser does not say what is a folder
 * before the drop; an item without a type is counted as one (a file without a known type is rare). */
export function countDragged(transfer: DataTransfer): { files: number; folders: number } {
  let files = 0
  let folders = 0
  for (const item of transfer.items) {
    if (item.kind !== 'file') continue
    if (item.type === '') folders++
    else files++
  }
  return { files, folders }
}

/** True when a drag carries files (not text or a link of the page itself). */
export function carriesFiles(transfer: DataTransfer | null): boolean {
  return Boolean(transfer && [...transfer.types].includes('Files'))
}
