/**
 * Name of the page shown in the top bar, from the sidebar's nav groups.
 * Detail pages such as /employees/123 take the name of their section ("People").
 */
export function pageTitle(pathname, groups, extra = {}) {
  if (extra[pathname]) return extra[pathname];
  const items = groups.flatMap(group => group.items);
  const match = items
    .filter(item => item.to !== "/" && (pathname === item.to || pathname.startsWith(`${item.to}/`)))
    .sort((a, b) => b.to.length - a.to.length)[0];
  return (match || items.find(item => item.to === "/") || items[0])?.label || "";
}
