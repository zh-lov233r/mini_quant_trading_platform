import os


def assert_private_file(case, path):
    if os.name == "nt":
        import win32security as security
        desc = security.GetFileSecurity(str(path), security.DACL_SECURITY_INFORMATION |
                                        security.OWNER_SECURITY_INFORMATION)
        acl = desc.GetSecurityDescriptorDacl()
        case.assertEqual(acl.GetAceCount(), 1)
        case.assertEqual(acl.GetAce(0)[2], desc.GetSecurityDescriptorOwner())
    else:
        case.assertEqual(path.stat().st_mode & 0o777, 0o600)
