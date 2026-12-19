import {createContext} from 'react';
import styles from './ResearchAppearance.module.css';

// Portaled menus and dialogs inherit the same appearance without changing other workspaces.
export const ResearchAppearanceContext = createContext(false);
export const researchAppearance = styles.appearance;
