// Folder groups: a list of file rows cut into at most `max` groups by folder. Pure functions, no DOM.
//
// The rule is the server's (gui_focus.folder_groups), and both are held to the cases `folders` of
// tests/focus-contract.json:
//
// 1. A path is split at `/` only and taken as the model holds it (no case folding, no normalising;
//    a backslash is part of a name). A folder and a file of one name are two children.
// 2. A chain of single children is one group, named by its deepest part: a group of one file is the file.
// 3. Start with one group, the whole tree. While there are fewer than `max` groups, open the group with
//    the most files that can be opened (a folder that is no rest group and was not set aside; ties by
//    path) into its children. When they all fit they take its place. Otherwise the children of 2 or more
//    files are kept, largest first (ties by path), as many as fit beside one rest group, and every other
//    child goes into that rest group (`path`: the folder, `rest`: true). When no child has 2 files the
//    group is set aside and stays whole.
// 4. Groups that are no rest group come first, by files descending, then path; rest groups after them, by path.
//
// Paths compare by Unicode code point (the server's string order), not by UTF-16 code unit.
//
// The server makes the folder rows of a Focus answer from every file of a relation (6 rows). This module
// groups lists the browser holds whole: the page of an expanded code group, and later document folders.

export const GROUPS_MAX = 40;

export function byCodePoint(a, b) {
  const left = Array.from(a);
  const right = Array.from(b);
  for (let i = 0; i < left.length && i < right.length; i += 1) {
    const difference = left[i].codePointAt(0) - right[i].codePointAt(0);
    if (difference) return difference;
  }
  return left.length - right.length;
}

// A folder of the tree, or a file (a leaf: no children). The counts are of everything below it;
// `items` are the places, in the list given, of the rows of a file.
const part = (path, leaf) => ({ path, leaf, children: new Map(), files: 0, confirmed: 0, suggested: 0, items: [] });

// The folder itself, or the one child it has, followed down.
function merged(folder) {
  let found = folder;
  while (found.children.size === 1) found = found.children.values().next().value;
  return found;
}

const largestFirst = (a, b) => b.files - a.files || byCodePoint(a.path, b.path);

function placesBelow(folder, into = []) {
  into.push(...folder.items);
  for (const child of folder.children.values()) placesBelow(child, into);
  return into;
}

// At most `max` groups {path, files, confirmed, suggested, rest, folders, rows} that between them hold
// every row of `items` ({path, status, ...}: one row is one binding of a file) exactly once.
// `files` counts distinct paths; `confirmed` and `suggested` count rows (a status that is not
// `confirmed` counts as suggested, as on the server), so the groups' counts always add up to the rows
// given. `rows` are the group's rows in the order they were given. `rest` marks the group that gathers
// what did not get a group of its own below the folder `path`; `folders` says how many folders it
// gathers (the folders directly below `path` that have no group of their own; 0 for every other group)
// and `files` how many files, the ones inside those folders included.
export function folderGroups(items, max = GROUPS_MAX) {
  if (!(max >= 1)) return [];
  const root = part('', false);
  items.forEach((item, place) => {
    const names = String(item.path).split('/');
    const trail = [root];
    names.forEach((name, depth) => {
      const leaf = depth === names.length - 1;
      const key = `${leaf ? 'f' : 'd'}${name}`;
      const { children } = trail[trail.length - 1];
      if (!children.has(key)) children.set(key, part(names.slice(0, depth + 1).join('/'), leaf));
      trail.push(children.get(key));
    });
    const file = trail[trail.length - 1];
    const fresh = !(file.confirmed || file.suggested);
    for (const folder of trail) {
      if (fresh) folder.files += 1;
      if (item.status === 'confirmed') folder.confirmed += 1;
      else folder.suggested += 1;
    }
    file.items.push(place);
  });
  if (!root.files) return [];
  let own = [merged(root)]; // the folders and files that have a group of their own
  const rests = []; // {folder, parts}: the children a folder's rest group holds
  const aside = new Set(); // the folders that stay whole
  while (own.length + rests.length < max) {
    const openable = own.filter((group) => !group.leaf && !aside.has(group));
    if (!openable.length) break;
    const target = openable.reduce((best, group) => (largestFirst(group, best) < 0 ? group : best));
    const direct = [...target.children.values()];
    const children = direct.map(merged);
    const room = max - own.length - rests.length + 1; // groups the children of `target` can take
    let kept = children;
    if (children.length > room) {
      kept = children.filter((child) => child.files >= 2).sort(largestFirst).slice(0, room - 1);
      if (!kept.length) {
        aside.add(target);
        continue;
      }
      const left = children.map((child, at) => ({ child, folder: !direct[at].leaf })).filter(({ child }) => !kept.includes(child));
      rests.push({ folder: target, parts: left.map(({ child }) => child), folders: left.filter(({ folder }) => folder).length });
    }
    own = own.filter((group) => group !== target).concat(kept);
  }
  const sum = (parts, field) => parts.reduce((total, one) => total + one[field], 0);
  const group = (path, parts, rest, folders = 0) => ({ path, files: sum(parts, 'files'), confirmed: sum(parts, 'confirmed'), suggested: sum(parts, 'suggested'), rest,
    folders, rows: parts.flatMap((one) => placesBelow(one)).sort((a, b) => a - b).map((place) => items[place]) });
  return [...own.sort(largestFirst).map((one) => group(one.path, [one], false)),
    ...rests.sort((a, b) => byCodePoint(a.folder.path, b.folder.path)).map(({ folder, parts, folders }) => group(folder.path, parts, true, folders))];
}

// A file's path below the folder of its group: the folder's own part is left out. A path that is not
// below the folder (the group is that one file, or the application folder) stays whole.
export function below(path, folder) {
  return folder && path.startsWith(`${folder}/`) ? path.slice(folder.length + 1) : path;
}
