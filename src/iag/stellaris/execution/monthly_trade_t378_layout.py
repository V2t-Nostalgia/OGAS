"""Named leaves of the current factory-owned monthly persistent value."""
from .monthly_trade_t378_profile import COMMAND_NAMES, COMMAND_SIZE, FIELDS, PE_SHA256


def handles(command):
    return command.get("token_name",command.get("name")) in COMMAND_NAMES


def population_complete(command, platform):
    if (platform!="windows-x64" or not handles(command) or command.get("size")!=COMMAND_SIZE
            or command.get("monthly_trade_t378_sha256")!=PE_SHA256):
        return False
    fields=command.get("fields",[])
    if len(fields)!=len(FIELDS):
        return False
    expected={"resource":"definition_pointer","country":"ref"}
    return all(f.get("name") in FIELDS and f.get("offset")==FIELDS[f["name"]]
               and f.get("storage_kind")==expected.get(f["name"],"i32")
               and (f.get("definition_type")=="CStrategicResource" if f["name"]=="resource" else
                    f.get("ref",f.get("reference_type"))=="CCountry" if f["name"]=="country" else True)
               and not f.get("native_assignment_required",False) for f in fields) and len({f["name"] for f in fields})==len(FIELDS)
