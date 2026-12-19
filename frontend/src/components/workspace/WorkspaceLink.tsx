import NextLink from 'next/link';
import { forwardRef, type ComponentProps } from 'react';
import { useWorkspaceTab } from './WorkspaceTabContext';
import { hrefString, tabRoute } from './workspaceTabState';
const WorkspaceLink = forwardRef<HTMLAnchorElement, ComponentProps<typeof NextLink>>(function WorkspaceLink({ onClick, href, ...props }, ref) {
  const tab = useWorkspaceTab();
  return <NextLink {...props} href={href} ref={ref} onClick={event => {
    onClick?.(event);
    if (!tab || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || props.target === '_blank' || props.download) return;
    const path = hrefString(href);
    if (!tabRoute(path)) return;
    event.preventDefault();
    void (props.replace ? tab.router.replace(path) : tab.router.push(path));
  }} />;
});
export default WorkspaceLink;
